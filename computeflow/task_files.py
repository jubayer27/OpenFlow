"""Bounded workspace context and exact text edits for saved task threads."""

from __future__ import annotations

import ast
import base64
import difflib
import hashlib
import io
import json
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from pydantic import BaseModel, ConfigDict, Field

from computeflow.local_companion import _resolve_safe_path, workspace_root

TEXT_LIMIT = 256_000
EDIT_LIMIT = 64_000
IMAGE_LIMIT = 512_000
TEXT_SUFFIXES = {
    ".c",
    ".cfg",
    ".cpp",
    ".cs",
    ".css",
    ".csv",
    ".go",
    ".h",
    ".hpp",
    ".html",
    ".ini",
    ".java",
    ".js",
    ".json",
    ".jsx",
    ".kt",
    ".md",
    ".php",
    ".py",
    ".rb",
    ".rs",
    ".sh",
    ".sql",
    ".svg",
    ".tex",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}
IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
_edit_lock = Lock()


class TaskFiles(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paths: list[str] = Field(default_factory=list, max_length=4)
    edit_target: str | None = Field(default=None, max_length=240)
    edit_targets: list[str] = Field(
        default_factory=list,
        max_length=4,
        exclude_if=lambda value: not value,
    )

    def selected_edit_targets(self) -> list[str]:
        combined: list[str] = []
        if self.edit_target:
            combined.append(self.edit_target)
        for item in self.edit_targets:
            if not item or len(item) > 240:
                raise ValueError("Invalid edit target path")
            if item not in combined:
                combined.append(item)
        if len(combined) > 4:
            raise ValueError("Select up to four files to edit")
        return combined


class Replacement(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    old: str = Field(min_length=1, max_length=8000)
    new: str = Field(max_length=10_000)


class FileChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    summary: str = Field(min_length=1, max_length=600)
    edits: list[Replacement] = Field(min_length=1, max_length=8)


class TargetedFileChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    path: str = Field(min_length=1, max_length=240)
    edits: list[Replacement] = Field(min_length=1, max_length=8)


class MultiFileChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    summary: str = Field(min_length=1, max_length=600)
    files: list[TargetedFileChange] = Field(min_length=1, max_length=4)


class StaleFile(ValueError):
    """The preview and current workspace no longer match."""


@contextmanager
def _parent_handle(path: Path) -> Iterator[int]:
    root = workspace_root()
    relative = path.relative_to(root)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    descriptor = os.open(root, flags)
    try:
        for directory in relative.parts[:-1]:
            child = os.open(directory, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


def _read_file(parent: int, path: Path, limit: int) -> tuple[bytes, os.stat_result]:
    fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Only regular workspace files can be attached")
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"{path.name} exceeds the workspace attachment limit")
    return raw, info


def _read(path: Path, limit: int) -> bytes:
    with _parent_handle(path) as parent:
        return _read_file(parent, path, limit)[0]


def _workspace_path(relative: str) -> Path:
    resolved = _resolve_safe_path(relative)
    lexical = workspace_root() / relative.replace("\\", "/")
    if resolved != lexical:
        raise ValueError("Choose a file directly in the workspace without a symlink")
    return resolved


def _text(raw: bytes) -> str:
    try:
        value = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("This file must be UTF-8 text") from error
    if "\x00" in value:
        raise ValueError("Binary data cannot be used as text")
    return value


def _document(raw: bytes) -> str:
    try:
        with ZipFile(io.BytesIO(raw)) as archive, archive.open("word/document.xml") as stream:
            xml = stream.read(TEXT_LIMIT + 1)
        if len(xml) > TEXT_LIMIT or "<!" in _text(xml):
            raise ValueError("The Word document exceeds the supported text extraction limits")
        root = ElementTree.fromstring(xml)
    except (BadZipFile, KeyError, RuntimeError, ElementTree.ParseError) as error:
        raise ValueError("Cannot extract text from this Word document") from error
    prefix = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs = [
        "".join(node.text or "" for node in paragraph.iter(prefix + "t"))
        for paragraph in root.iter(prefix + "p")
    ]
    return "\n".join(paragraphs)


# Characters shared by files that are only read; a single file gets all of it.
READING_LIMIT = 7200
READING_MINIMUM = 1800


def _reading_limit(text: str, files: int) -> int:
    share = READING_LIMIT // max(1, files)
    # The whole message has a byte limit, and some scripts need three bytes per character.
    share = share * len(text) // max(1, len(text.encode()))
    return max(READING_MINIMUM, share)


def _excerpt(text: str, prompt: str, limit: int, *, exact: bool = False) -> str:
    if len(text) <= limit:
        return text
    # Keep one contiguous excerpt so code the model quotes is still an exact source span.
    candidates = re.findall(r"[A-Za-z_][A-Za-z_0-9]{3,}", prompt)
    terms = sorted(set(candidates), key=lambda term: ("_" not in term, -len(term), term))
    needle = next((term for term in terms if term in text), "")
    start = max(0, text.find(needle) - limit // 3) if needle else 0
    excerpt = text[start : start + limit]
    return excerpt if exact else f"[Excerpt starting at character {start}]\n{excerpt}"


def workspace_context(files: TaskFiles, prompt: str) -> tuple[list[dict], list[str], dict | None]:
    paths = list(dict.fromkeys(files.paths))
    targets = files.selected_edit_targets()
    target_set = set(targets)
    for target in targets:
        if target not in paths:
            if len(paths) >= 4:
                raise ValueError("Attach up to four files including the edit target")
            paths.append(target)
    chosen_excerpt_limit = (
        6500 if len(targets) <= 1 else max(2600, min(5000, 11_000 // len(targets)))
    )
    excerpts = []
    images = []
    target_snapshots: list[dict[str, str]] = []
    for relative in paths:
        path = _workspace_path(relative)
        suffix = path.suffix.lower()
        chosen = relative in target_set
        text_file = suffix in TEXT_SUFFIXES or path.name in {"Makefile", "Dockerfile"}
        if chosen and not text_file:
            raise ValueError("Only an existing UTF-8 text or source file can be edited")
        if suffix in IMAGE_TYPES:
            if len(images) >= 2:
                raise ValueError("Attach at most two workspace images")
            raw = _read(path, IMAGE_LIMIT)
            images.append(
                f"data:{IMAGE_TYPES[suffix]};base64,{base64.b64encode(raw).decode('ascii')}"
            )
            excerpts.append({"path": relative, "image": True})
            continue
        if suffix == ".docx":
            text = _document(_read(path, 2_000_000))
        elif text_file:
            raw = _read(path, EDIT_LIMIT if chosen else TEXT_LIMIT)
            text = _text(raw)
        else:
            raise ValueError("Attach text, source, Word DOCX, or an image supported by OpenFlow")
        if chosen:
            limit = chosen_excerpt_limit
        else:
            limit = READING_MINIMUM if targets else _reading_limit(text, len(paths))
        excerpts.append(
            {
                "path": relative,
                "content": _excerpt(text, prompt, limit, exact=chosen),
                "partial": len(text) > limit,
            }
        )
        if chosen:
            target_snapshots.append({"path": relative, "snapshot": _snapshot_digest(path, raw)})
    if not target_snapshots:
        edit = None
    elif len(target_snapshots) == 1:
        only = target_snapshots[0]
        edit = {"path": only["path"], "snapshot": only["snapshot"]}
    else:
        ordered_paths = [item["path"] for item in target_snapshots]
        edit = {
            "path": ", ".join(ordered_paths),
            "paths": ordered_paths,
            "targets": target_snapshots,
        }
    return excerpts, images, edit


def _snapshot_digest(path: Path, contents: bytes) -> str:
    return hashlib.sha256(os.fsencode(path) + b"\0" + contents).hexdigest()


def _strip_json_fence(answer: str) -> str:
    answer = answer.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n```", answer, flags=re.DOTALL)
    return fenced[1] if fenced else answer


def _apply_replacements(original: str, edits: list[Replacement], suffix: str) -> str:
    slots = []
    for edit in edits:
        # Source on disk may use CRLF while the model emits LF.
        old = edit.old
        new = edit.new
        if "\r\n" in original:
            old = old.replace("\r\n", "\n").replace("\n", "\r\n")
            new = new.replace("\r\n", "\n").replace("\n", "\r\n")
        start = original.find(old)
        if start < 0 or original.find(old, start + 1) >= 0:
            raise ValueError("An edit did not match exactly one place in the file")
        slots.append((start, start + len(old), new))
    updated = original
    last = len(original)
    for start, end, new in sorted(slots, reverse=True):
        if end > last:
            raise ValueError("The proposed replacements overlap")
        updated = updated[:start] + new + updated[end:]
        last = start
    if updated == original:
        raise ValueError("The proposal makes no change")
    if len(updated.encode("utf-8")) > EDIT_LIMIT:
        raise ValueError("The updated file exceeds the safe edit size")
    try:
        if suffix == ".py":
            ast.parse(updated)
        elif suffix == ".json":
            json.loads(updated)
    except (SyntaxError, ValueError) as error:
        raise ValueError("The edit would make the file syntactically invalid") from error
    return updated


def _edited_text(original: str, answer: str, suffix: str) -> str:
    cleaned = _strip_json_fence(answer)
    try:
        proposal = FileChange.model_validate_json(cleaned)
    except ValueError as error:
        raise ValueError(
            "The model did not return a valid edit. Ask for a smaller change."
        ) from error
    return _apply_replacements(original, proposal.edits, suffix)


def _parse_patch_edits(answer: str, allowed_paths: list[str]) -> dict[str, list[Replacement]]:
    cleaned = _strip_json_fence(answer)
    if len(allowed_paths) == 1:
        try:
            single = FileChange.model_validate_json(cleaned)
            return {allowed_paths[0]: single.edits}
        except ValueError:
            pass
    try:
        multi = MultiFileChange.model_validate_json(cleaned)
    except ValueError as error:
        raise ValueError(
            "The model did not return a valid edit. Ask for a smaller change."
        ) from error
    allowed_set = set(allowed_paths)
    by_path: dict[str, list[Replacement]] = {}
    for entry in multi.files:
        if entry.path not in allowed_set:
            raise ValueError("The proposed edit references a file outside the selected edit targets")
        if entry.path in by_path:
            raise ValueError("The proposed edit repeats the same target file")
        by_path[entry.path] = entry.edits
    return by_path


def _unified_diff(relative: str, original: str, updated: str) -> str:
    lines = difflib.unified_diff(
        original.splitlines(keepends=True),
        updated.splitlines(keepends=True),
        fromfile=relative,
        tofile=relative,
    )
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        for line in lines
    )


def _patch_approval_digest(
    targets_meta: list[dict[str, str]],
    resolved_paths: dict[str, Path],
    original_raw: dict[str, bytes],
    updated_raw: dict[str, bytes],
    *,
    legacy_single: bool,
) -> str:
    if legacy_single and len(targets_meta) == 1:
        rel = targets_meta[0]["path"]
        return _snapshot_digest(
            resolved_paths[rel], original_raw[rel] + b"\0" + updated_raw[rel]
        )
    hasher = hashlib.sha256(b"openflow-multifile-patch-v1\0")
    for item in targets_meta:
        rel = item["path"]
        orig = original_raw[rel]
        changed = updated_raw.get(rel, orig)
        touched = b"1" if rel in updated_raw else b"0"
        hasher.update(os.fsencode(resolved_paths[rel]) + b"\0")
        hasher.update(touched + b"\0")
        hasher.update(str(len(orig)).encode("ascii") + b":" + orig + b"\0")
        hasher.update(str(len(changed)).encode("ascii") + b":" + changed + b"\0")
    return hasher.hexdigest()


@contextmanager
def _open_parent_handles(paths: dict[str, Path]) -> Iterator[dict[str, int]]:
    handles: dict[str, int] = {}
    stack: list[object] = []
    try:
        for rel, path in paths.items():
            ctx = _parent_handle(path)
            handles[rel] = ctx.__enter__()
            stack.append(ctx)
        yield handles
    finally:
        for ctx in reversed(stack):
            ctx.__exit__(None, None, None)


def _write_temp_file(parent: int, mode: int, payload: bytes) -> str:
    temporary = f".openflow-edit-{uuid4().hex}"
    descriptor = os.open(
        temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent
    )
    try:
        with os.fdopen(descriptor, "wb") as stream:
            os.fchmod(stream.fileno(), stat.S_IMODE(mode) & 0o777)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        try:
            os.unlink(temporary, dir_fd=parent)
        except FileNotFoundError:
            pass
        raise
    return temporary


def task_edit(edit: dict, answer: str, approval: str | None = None) -> dict:
    legacy_single = "targets" not in edit
    targets_meta: list[dict[str, str]] = (
        [{"path": edit["path"], "snapshot": edit["snapshot"]}]
        if legacy_single
        else list(edit["targets"])
    )
    ordered_targets = [item["path"] for item in targets_meta]
    resolved_paths = {rel: _workspace_path(rel) for rel in ordered_targets}

    with _edit_lock, _open_parent_handles(resolved_paths) as parents:
        original_raw: dict[str, bytes] = {}
        initial_stats: dict[str, os.stat_result] = {}
        for item in targets_meta:
            rel = item["path"]
            path = resolved_paths[rel]
            raw, info = _read_file(parents[rel], path, EDIT_LIMIT)
            if _snapshot_digest(path, raw) != item["snapshot"]:
                msg = (
                    "The workspace file changed since this task ran. Run the task again."
                    if legacy_single
                    else f"The workspace file {rel} changed since this task ran. Run the task again."
                )
                raise StaleFile(msg)
            original_raw[rel] = raw
            initial_stats[rel] = info

        edits_by_path = _parse_patch_edits(answer, ordered_targets)
        updated_raw: dict[str, bytes] = {}
        file_diffs: list[dict[str, str]] = []
        for rel in ordered_targets:
            if rel not in edits_by_path:
                continue
            original_text = _text(original_raw[rel])
            updated_text = _apply_replacements(
                original_text, edits_by_path[rel], resolved_paths[rel].suffix.lower()
            )
            updated_raw[rel] = updated_text.encode("utf-8")
            file_diffs.append(
                {"path": rel, "diff": _unified_diff(rel, original_text, updated_text)}
            )

        if not updated_raw:
            raise ValueError("The proposal makes no change")

        token = _patch_approval_digest(
            targets_meta,
            resolved_paths,
            original_raw,
            updated_raw,
            legacy_single=legacy_single,
        )
        changed_paths = [item["path"] for item in file_diffs]
        label_path = edit["path"] if legacy_single else ", ".join(changed_paths)

        if approval is None:
            combined_diff = "\n".join(item["diff"].rstrip("\n") for item in file_diffs) + "\n"
            if legacy_single:
                return {"path": edit["path"], "diff": file_diffs[0]["diff"], "approval": token}
            return {
                "path": label_path,
                "paths": changed_paths,
                "files": file_diffs,
                "diff": combined_diff,
                "approval": token,
            }

        if approval != token:
            raise StaleFile("Review the latest preview before applying the edit")

        staged_temps: dict[str, str] = {}
        replaced: list[str] = []
        try:
            for rel in changed_paths:
                staged_temps[rel] = _write_temp_file(
                    parents[rel], initial_stats[rel].st_mode, updated_raw[rel]
                )

            # Re-verify every target file in the patch before committing any rename.
            for item in targets_meta:
                rel = item["path"]
                current, state = _read_file(parents[rel], resolved_paths[rel], EDIT_LIMIT)
                init = initial_stats[rel]
                if current != original_raw[rel] or (
                    state.st_dev,
                    state.st_ino,
                    state.st_mode,
                ) != (init.st_dev, init.st_ino, init.st_mode):
                    raise StaleFile("The workspace file changed while applying the edit")

            try:
                for rel in changed_paths:
                    os.replace(
                        staged_temps[rel],
                        resolved_paths[rel].name,
                        src_dir_fd=parents[rel],
                        dst_dir_fd=parents[rel],
                    )
                    del staged_temps[rel]
                    replaced.append(rel)
            except Exception:
                # Best-effort atomic rollback of already-replaced files on mid-commit failure.
                for prev in reversed(replaced):
                    try:
                        rb_tmp = _write_temp_file(
                            parents[prev], initial_stats[prev].st_mode, original_raw[prev]
                        )
                        os.replace(
                            rb_tmp,
                            resolved_paths[prev].name,
                            src_dir_fd=parents[prev],
                            dst_dir_fd=parents[prev],
                        )
                    except OSError:
                        pass
                raise
        finally:
            for rel, temp_name in list(staged_temps.items()):
                try:
                    os.unlink(temp_name, dir_fd=parents[rel])
                except FileNotFoundError:
                    pass

        if legacy_single:
            return {"path": edit["path"], "applied": True}
        return {"path": label_path, "paths": changed_paths, "applied": True}
