// Builds one scene from data and shows any moment of it. Nothing here depends on the clock:
// seek(n) alone decides what is visible, so every frame can be made again exactly.
"use strict";
(() => {
  const SVG = "http://www.w3.org/2000/svg";
  let scene, moves, films;

  // --- small tools --------------------------------------------------------------------------
  const make = (parent, kind, name = "", text) => {
    const item = document.createElement(kind);
    if (name) item.className = name;
    if (text !== undefined) item.textContent = text;
    parent.append(item);
    return item;
  };
  const draw = (parent, kind, values) => {
    const item = document.createElementNS(SVG, kind);
    for (const [key, value] of Object.entries(values)) item.setAttribute(key, value);
    parent.append(item);
    return item;
  };
  const clamp = (value) => Math.min(1, Math.max(0, value));
  const ease = {
    out: (t) => 1 - (1 - t) ** 4,
    both: (t) => (t < 0.5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2),
    // Goes a little too far and comes back.
    spring: (t) => (t >= 1 ? 1 : 1 - Math.exp(-6.5 * t) * Math.cos(9 * t)),
    flat: (t) => t,
  };

  // Every element has a list of moves. seek() adds them up into one transform.
  const track = (item, step) => {
    if (!moves.has(item)) moves.set(item, []);
    moves.get(item).push(step);
  };
  /** From an offset (rem, degrees, scale, opacity) to its place, starting at `at` seconds. */
  const enter = (item, at, from = {}, seconds = 0.6, how = ease.out) =>
    track(item, (t, now) => {
      const p = clamp((t - at) / seconds), left = 1 - how(p);
      now.x += (from.x ?? 0) * left;
      now.y += (from.y ?? 0) * left;
      now.turn += (from.turn ?? 0) * left;
      now.scale *= 1 - (1 - (from.scale ?? 1)) * left;
      now.show *= from.show === 1 ? 1 : clamp(p * 2.6);
    });
  const drift = (item, x, y, turn, pace, phase) =>
    track(item, (t, now) => {
      const g = t + scene.offset;
      now.x += x * Math.sin(g * pace + phase);
      now.y += y * Math.cos(g * pace * 0.83 + phase);
      now.turn += turn * Math.sin(g * pace * 0.71 + phase * 2);
    });
  const value = (item, step) => track(item, (t) => step(t, item));

  const keys = (text) => {
    // The longest word of a heading stands out. Of two equal words the later one counts.
    const words = text.split(/\s+/);
    let best = -1, length = words.length > 1 ? 3 : 99;
    words.forEach((word, n) => {
      const size = [...word.replace(/[^\p{L}]/gu, "")].length;
      if (size > length || (best >= 0 && size === length)) [best, length] = [n, size];
    });
    return best;
  };
  /** Words that rise out of a line, one after the other. */
  const rise = (parent, text, name, at, gap = 0.07) => {
    const box = make(parent, "div", name), key = keys(text);
    text.split(/\s+/).forEach((word, n) => {
      if (n) box.append(" ");
      const mask = make(box, "span", n === key ? "w key" : "w");
      const inner = make(mask, "span", "", word);
      enter(inner, at + n * gap, { y: 7, turn: 5, show: 1 }, 0.7);
      if (n === key) value(inner, (t) => inner.style.setProperty("--sweep", ease.both(clamp((t - at - n * gap - 0.45) / 0.5))));
    });
    return box;
  };
  /** The largest text size, in rem, that still fits the given share of its container. */
  const fit = (item, most, least, tall, room = item.parentElement) => {
    for (let size = most; ; size -= 0.25) {
      item.style.fontSize = `${size}rem`;
      const limit = room.clientHeight * tall;
      if (size <= least || (item.scrollHeight <= limit && item.scrollWidth <= item.clientWidth + 1)) return;
    }
  };
  /** Shrink a whole scene that is taller than its place. */
  const squeeze = (item) => {
    const room = item.clientHeight, need = item.scrollHeight;
    if (need > room + 2) item.style.zoom = Math.max(0.45, room / need);
  };

  const symbol = (parent, icon) => {
    if (icon.object) {
      const picture = make(parent, "img");
      picture.src = icon.object;
      return picture;
    }
    const svg = draw(parent, "svg", { viewBox: "0 0 256 256", fill: "currentColor" });
    for (const [d, faint] of icon.shapes) draw(svg, "path", { d, opacity: faint ? 0.28 : 1 });
    return svg;
  };
  const tile = (parent, icon) => {
    const box = make(parent, "div", "tile");
    symbol(box, icon);
    return box;
  };
  const number = (text) => {
    // "1,250" or "3.5" keeps its own separators while it counts.
    const digits = (text.split(".")[1] ?? "").length, grouped = text.includes(",");
    const goal = Number(text.replaceAll(",", ""));
    return (share) => (goal * share).toLocaleString("en-US", {
      minimumFractionDigits: digits, maximumFractionDigits: digits, useGrouping: grouped,
    });
  };

  // --- background ---------------------------------------------------------------------------
  const background = (root) => {
    const back = make(root, "div", "fill back");
    [[0.86, 0.1, "var(--accent)"], [0.1, 0.92, "var(--turn)"], [0.62, 0.6, "var(--accent)"]].forEach(
      ([x, y, tone], n) => {
        const side = scene.index % 2 ? 1 - x : x;
        const blob = make(back, "div", "blob");
        blob.style.cssText = `left:${side * 100}%;top:${y * 100}%;--tone:${tone};opacity:${n === 2 ? 0.4 : 1}`;
        drift(blob, 9, 7, 0, 0.35 + n * 0.12, n * 2.1);
      },
    );
    const pattern = make(back, "div", "pattern");
    const svg = draw(pattern, "svg", {});
    const cell = 128 * scene.unit, line = Math.max(1.5, 2 * scene.unit);
    if (scene.index % 4 === 0) {
      const all = draw(svg, "pattern", { id: "grid", width: cell, height: cell, patternUnits: "userSpaceOnUse" });
      draw(all, "path", { d: `M${cell} 0H0V${cell}`, fill: "none", stroke: "currentColor", "stroke-width": line });
      draw(svg, "rect", { width: "100%", height: "100%", fill: "url(#grid)" });
    } else if (scene.index % 4 === 1) {
      for (let n = 1; n < 9; n++) {
        draw(svg, "circle", { cx: "82%", cy: "20%", r: cell * n * 1.15, fill: "none", stroke: "currentColor", "stroke-width": line });
      }
    } else if (scene.index % 4 === 2) {
      const all = draw(svg, "pattern", { id: "dots", width: cell / 2, height: cell / 2, patternUnits: "userSpaceOnUse" });
      draw(all, "circle", { cx: cell / 4, cy: cell / 4, r: line * 1.6, fill: "currentColor" });
      draw(svg, "rect", { width: "100%", height: "100%", fill: "url(#dots)" });
    } else {
      const all = draw(svg, "pattern", { id: "rays", width: cell * 1.5, height: cell, patternUnits: "userSpaceOnUse", patternTransform: "rotate(-35)" });
      draw(all, "rect", { width: cell * 0.75, height: cell, fill: "currentColor", opacity: 0.45 });
      draw(svg, "rect", { width: "100%", height: "100%", fill: "url(#rays)" });
    }
    drift(pattern, 5, 4, 0, 0.3, scene.index);
    const canvas = make(back, "canvas", "grain");
    canvas.width = canvas.height = 256;
    const paint = canvas.getContext("2d"), noise = paint.createImageData(256, 256);
    let seed = 7;
    for (let n = 0; n < noise.data.length; n += 4) {
      seed = (seed * 16807) % 2147483647;
      noise.data[n] = noise.data[n + 1] = noise.data[n + 2] = seed & 255;
      noise.data[n + 3] = 255;
    }
    paint.putImageData(noise, 0, 0);
    canvas.style.cssText = "width:100%;height:100%";
  };

  // --- the graphics -------------------------------------------------------------------------
  const hero = (parent, at, small) => {
    const box = make(parent, "div", small ? "hero small" : "hero");
    const halo = make(box, "div", "halo");
    enter(halo, at, { scale: 0.3 }, 0.9);
    value(halo, () => {});
    if (!small) {
      const orbit = make(box, "div", "orbit");
      enter(orbit, at + 0.1, { scale: 0.5 }, 0.9);
      track(orbit, (t, now) => { now.turn += t * 9; });
    }
    const main = symbol(box, scene.icon);
    enter(main, at, { scale: 0.2, turn: -24 }, 1, ease.spring);
    drift(main, 0, 0.9, 3, 1.5, 0);
    if (!small) {
      (scene.extras ?? []).forEach((icon, n) => {
        const moon = tile(box, icon);
        moon.classList.add("moon");
        const from = (n / scene.extras.length) * Math.PI * 2 - 0.7;
        enter(moon, at + 0.35 + n * 0.14, { scale: 0 }, 0.8, ease.spring);
        track(moon, (t, now) => {
          const angle = from + t * 0.16;
          now.x += Math.cos(angle) * box.offsetWidth / 2 / scene.rem;
          now.y += Math.sin(angle) * box.offsetWidth / 2 / scene.rem;
        });
      });
    }
    return box;
  };

  const heading = (parent, at = 0.1) => scene.title && rise(parent, scene.title, "head", at, 0.05);
  const cue = (n) => scene.items[n].at;
  /** An empty place that shows from the start what is still to come, and fills at its cue. */
  const reveal = (panel, n, from) => {
    const first = 0.25 + n * 0.09, at = cue(n);
    for (const part of panel.children) enter(part, at, { x: 1.5 }, 0.45);
    track(panel, (t, now) => {
      const p = clamp((t - at) / 0.65), left = 1 - ease.spring(p);
      now.scale *= 1 - 0.05 * left;
      now.x += (from.x ?? 0) * (1 - ease.out(clamp((t - first) / 0.6)));
      now.y += (from.y ?? 0) * (1 - ease.out(clamp((t - first) / 0.6)));
      now.show *= clamp((t - first) / 0.3) * (0.62 + 0.38 * clamp(p * 3));
    });
  };
  /** The item that is being spoken about gets a border. */
  const spotlight = (panel, n) => {
    const lit = make(panel, "div", "lit"), until = scene.items[n + 1]?.at ?? 1e6;
    value(lit, (t) => { lit.style.opacity = clamp((t - cue(n) - 0.1) / 0.2) * clamp((until - t) / 0.25); });
  };

  const graphics = {
    title(safe) {
      safe.classList.add("stack");
      if (scene.icon) hero(safe, 0.05, scene.shape !== "landscape");
      const words = make(safe, "div", "words");
      const big = rise(words, scene.title, "big", 0.12, 0.08);
      if (scene.shape === "landscape" && scene.icon) safe.append(safe.firstChild);
      fit(big, 10, 4, scene.icon && scene.shape !== "landscape" ? 0.62 : 0.95, safe);
    },
    object(safe) {
      safe.classList.add("stack");
      hero(safe, 0.05);
      if (!scene.title) return;
      const words = make(safe, "div", "words");
      const big = rise(words, scene.title, "big", 0.25, 0.07);
      fit(big, 7, 3.6, scene.shape === "landscape" ? 0.9 : 0.4, safe);
    },
    points(safe) {
      heading(safe);
      const rows = make(safe, "div", scene.items.length % 2 ? "rows odd" : "rows");
      scene.items.forEach((item, n) => {
        const row = make(rows, "div", "panel row");
        tile(row, item.icon);
        make(row, "div", "", item.text);
        reveal(row, n, { x: -9 });
        spotlight(row, n);
      });
    },
    steps(safe) {
      heading(safe);
      const box = make(safe, "div", "steps");
      const dots = scene.items.map((item, n) => {
        const step = make(box, "div", "step");
        const dot = make(step, "div", "dot", String(n + 1));
        enter(dot, cue(n), { scale: 0.4 }, 0.7, ease.spring);
        const say = make(step, "div", "panel say");
        tile(say, item.icon);
        make(say, "div", "", item.text);
        reveal(say, n, scene.shape === "landscape" ? { y: 4 } : { x: 6 });
        spotlight(say, n);
        return dot;
      });
      const wide = scene.shape === "landscape";
      dots.slice(1).forEach((dot, n) => {
        const rail = make(box, "div", "rail"), before = dots[n];
        const place = (one) => (wide ? one.parentElement.offsetLeft + one.offsetLeft - (one.offsetParent === box ? one.parentElement.offsetLeft : 0) : one.offsetTop);
        const from = place(before) + (wide ? before.offsetWidth : before.offsetHeight) / 2;
        rail.style[wide ? "left" : "top"] = `${from}px`;
        rail.style[wide ? "width" : "height"] = `${place(dot) - place(before)}px`;
        value(rail, (t) => { rail.style.transform = `scale${wide ? "X" : "Y"}(${ease.both(clamp((t - cue(n + 1) + 0.35) / 0.4))})`; });
      });
    },
    number(safe) {
      safe.classList.add(scene.shape === "landscape" ? "side" : "middle");
      const count = number(scene.value), at = scene.items[0]?.at ?? 0.2;
      const grow = (t) => ease.out(clamp((t - at) / 1.3));
      const text = (t) => `${scene.prefix ?? ""}${count(grow(t))}${scene.suffix ?? ""}`;
      let place = safe;
      if (scene.share !== undefined) {
        place = make(safe, "div", "ring");
        const svg = draw(place, "svg", { viewBox: "0 0 200 200" }), round = 2 * Math.PI * 88;
        draw(svg, "circle", { cx: 100, cy: 100, r: 88, fill: "none", stroke: "var(--line)", "stroke-width": 17 });
        const arc = draw(svg, "circle", { cx: 100, cy: 100, r: 88, fill: "none", stroke: "var(--mark)", "stroke-width": 17, "stroke-linecap": "round", "stroke-dasharray": round });
        value(arc, (t) => {
          const share = grow(t) * scene.share;
          arc.setAttribute("stroke-dashoffset", round * (1 - share));
          arc.setAttribute("opacity", share > 0.004 ? 1 : 0);
        });
        enter(place, 0.05, { scale: 0.7 }, 0.8, ease.spring);
      } else if (scene.icon) {
        hero(safe, 0.05, true);
      }
      const words = scene.share === undefined ? make(place, "div") : place;
      const big = make(words, "div", "count", text(1e6));
      const most = scene.share === undefined ? 17 : 12;
      big.style.fontSize = `${most}rem`;
      const room = scene.share === undefined ? (scene.shape === "landscape" ? safe.clientWidth * 0.6 : safe.clientWidth) : place.clientWidth * 0.66;
      if (big.scrollWidth > room || big.offsetWidth > room) big.style.fontSize = `${(most * room) / Math.max(big.offsetWidth, big.scrollWidth)}rem`;
      value(big, (t) => { big.textContent = text(t); });
      if (scene.share === undefined) enter(big, at - 0.1, { scale: 0.6 }, 0.8, ease.spring);
      if (scene.title) {
        const label = make(scene.share === undefined ? words : safe, "div", "label", scene.title);
        label.style.marginTop = scene.share === undefined ? "2.2rem" : "";
        enter(label, at + 0.35, { y: 3 });
      }
    },
    bars(safe) {
      heading(safe);
      const box = make(safe, "div", "bars"), top = Math.max(...scene.items.map((i) => Math.abs(i.value)));
      scene.items.forEach((item, n) => {
        const bar = make(box, "div", Math.abs(item.value) === top ? "bar most" : "bar");
        const line = make(bar, "div", "top");
        make(line, "span", "", item.text);
        const count = number(item.shown), figure = make(line, "b");
        const fill = make(make(bar, "div", "track"), "i");
        const share = Math.max(0.03, Math.abs(item.value) / (top || 1));
        fill.style.width = `${share * 100}%`;
        const grow = (t) => ease.out(clamp((t - cue(n)) / 1));
        value(fill, (t) => { fill.style.transform = `translateX(${(grow(t) - 1) * 100}%)`; });
        value(figure, (t) => { figure.textContent = `${item.prefix ?? ""}${count(grow(t))}${item.suffix ?? ""}`; });
        enter(line, cue(n) - 0.1, { y: 2 });
      });
    },
    compare(safe) {
      heading(safe);
      const box = make(safe, "div", "versus");
      scene.items.slice(0, 2).forEach((item, n) => {
        const good = scene.better === n;
        const card = make(box, "div", `panel ${good ? "good" : scene.better === undefined ? "" : "less"}`);
        if (item.icon) tile(card, item.icon);
        make(card, "div", "", item.text);
        reveal(card, n, { x: n ? 9 : -9 });
      });
      const badge = make(box, "div", "vs", "VS");
      enter(badge, cue(1) + 0.15, { scale: 0, turn: -90 }, 0.7, ease.spring);
    },
    quote(safe) {
      const box = make(safe, "div", "quote");
      value(box, (t) => box.style.setProperty("--sweep", ease.both(clamp(t / 0.6))));
      const said = scene.words.length ? scene.words : scene.title.split(/\s+/).map((w, n) => [w, 0.2 + n * 0.12]);
      said.forEach(([word, at], n) => {
        if (n) box.append(" ");
        const item = make(box, "span", "", word);
        value(item, (t) => { item.style.opacity = 0.24 + 0.76 * clamp((t - at + 0.06) / 0.18); });
      });
      fit(box, 6.6, 3, 1, safe);
    },
    closing(safe) {
      safe.classList.add("middle");
      const party = make(safe.parentElement, "div", "fill");
      const colors = ["var(--accent)", "var(--mark)", "var(--turn)", "var(--ink)"];
      for (let n = 0; n < 46; n++) {
        const bit = make(party, "div", "spark"), side = n % 2 ? 1 : -1;
        bit.style.cssText = `left:${side > 0 ? -2 : 102}%;top:62%;background:${colors[n % 4]}`;
        const far = 14 + ((n * 37) % 50), high = 34 + ((n * 23) % 40), spin = (n * 71) % 360;
        track(bit, (t, now) => {
          const p = Math.max(0, t - 0.25 - (n % 7) * 0.02);
          now.x += side * far * ease.out(clamp(p / 1.6));
          now.y += -high * Math.min(p, 1.2) * 1.3 + 30 * p * p;
          now.turn += spin + p * 260 * side;
          now.show *= p > 0 ? clamp(2.6 - p) : 0;
        });
      }
      if (scene.mark) {
        const logo = make(safe, "img", scene.mark.plate ? "mark plate" : "mark");
        logo.src = scene.mark.url;
        enter(logo, 0.1, { scale: 0.4 }, 0.9, ease.spring);
      } else if (scene.icon) {
        hero(safe, 0.05, true);
      }
      if (scene.title) fit(rise(safe, scene.title, "big", 0.3, 0.07), 7.6, 3.8, 0.6, safe);
    },
    media(safe, root) {
      const { still, film, layout } = scene.media;
      const place = layout === "frame" ? make(safe, "div", "frame") : make(root, "div", "fill");
      const add = (name) => {
        const shot = make(place, "img", `shot ${name}`);
        if (film) films.push(shot);
        else shot.src = still;
        return shot;
      };
      if (layout === "frame") {
        safe.classList.add("framed");
        // The frame takes the shape of the picture, so that little of it is lost.
        const wide = scene.shape === "landscape", room = wide ? safe.clientWidth * 0.56 : safe.clientWidth;
        const most = wide ? safe.clientHeight : safe.clientHeight - (scene.title ? 15 * scene.rem : 0);
        const shape = Math.min(2, Math.max(0.6, scene.media.shape ?? 1)), width = Math.min(room, most * shape);
        place.style.cssText = `width:${width}px;height:${Math.min(most, width / shape)}px;flex:none`;
        const shot = add("");
        enter(place, 0.02, { y: 5, scale: 0.86, turn: scene.index % 2 ? 3 : -3 }, 0.9, ease.spring);
        if (!film) camera(shot);
        if (scene.title) {
          const words = make(safe, "div", "words");
          fit(rise(words, scene.title, "big", 0.3, 0.06), 5.4, 3.2, scene.shape === "landscape" ? 0.9 : 0.3, safe);
        }
        return;
      }
      safe.remove();
      if (layout === "whole") add("far");
      const shot = add(layout === "whole" ? "whole" : "");
      if (!film && layout !== "whole") camera(shot);
      make(root, "div", "fill shade");
      if (scene.title) {
        const over = make(root, "div", "over"), bar = make(over, "i");
        value(bar, (t) => { bar.style.transform = `scaleY(${ease.both(clamp((t - 0.15) / 0.45))})`; });
        rise(over, scene.title, "head", 0.25, 0.06);
      }
    },
  };
  /** A slow camera move over a still picture. */
  const camera = (shot) => {
    const kind = scene.index % 4, long = scene.frames / scene.fps;
    track(shot, (t, now) => {
      const p = clamp(t / long), q = kind % 2 ? 1 - p : p;
      now.scale *= kind < 2 ? 1.02 + 0.13 * q : 1.13;
      if (kind > 1) now.x += (q - 0.5) * 0.1 * (shot.parentElement.offsetWidth / scene.rem);
    });
  };

  const captions = (root) => {
    const box = make(root, "div", scene.kind === "media" && scene.media.layout !== "frame" ? "captions" : "captions quiet");
    for (const group of scene.captions) {
      const line = make(box, "div", "line");
      const words = group.words.map(([word, from], n) => {
        if (n) line.append(" ");
        return [make(line, "span", "", word), from, group.words[n + 1]?.[1] ?? group.until];
      });
      value(line, (t) => {
        const seen = t >= group.from && t < group.until;
        line.style.visibility = seen ? "visible" : "hidden";
        if (!seen) return;
        for (const [word, from, until] of words) {
          const now = t >= from && t < until;
          word.className = now ? "now" : "";
          word.style.transform = now ? `scale(${1 + 0.09 * (1 - ease.out(clamp((t - from) / 0.2)))})` : "";
        }
      });
      enter(line, group.from, { scale: 0.86, y: 1 }, 0.22);
    }
  };

  // --- what OpenFlow calls ------------------------------------------------------------------
  const flush = (t) => {
    for (const [item, steps] of moves) {
      const now = { x: 0, y: 0, turn: 0, scale: 1, show: 1, moved: false };
      let plain = true;
      for (const step of steps) if (step.length > 1) { step(t, now); plain = false; } else step(t);
      if (plain) continue;
      const base = scene.rem;
      item.style.transform = `translate(${now.x * base}px,${now.y * base}px) rotate(${now.turn}deg) scale(${now.scale})`;
      item.style.opacity = now.show;
    }
  };

  window.stage = {
    async show(data) {
      scene = data;
      moves = new Map();
      films = [];
      const [width, height] = [innerWidth, innerHeight], short = Math.min(width, height);
      scene.unit = short / 1080;
      scene.rem = 16 * scene.unit;
      scene.shape = width > height ? "landscape" : width < height ? "portrait" : "square";
      document.documentElement.style.fontSize = `${scene.rem}px`;
      document.body.textContent = "";
      const root = make(document.body, "div", `fill ${scene.theme} ${scene.shape} ${scene.captions.length ? "spoken" : ""} ${scene.logo ? "branded" : ""}`);
      for (const [name, color] of Object.entries(scene.colors)) root.style.setProperty(`--${name}`, color);
      await Promise.all(["800 20px Display", "700 20px Display", "600 20px Text", "800 20px Text"].map((f) => document.fonts.load(f)));
      background(root);
      const safe = make(root, "div", "safe");
      graphics[scene.kind](safe, root);
      if (safe.isConnected) squeeze(safe);
      if (scene.captions.length) captions(root);
      if (scene.logo) {
        const logo = make(root, "img", scene.logo.plate ? "logo plate" : "logo");
        logo.src = scene.logo.url;
      }
      if (scene.credit) make(root, "div", "credit", scene.credit);
      await Promise.all([...document.images].filter((i) => i.src).map((i) => i.decode()));
    },
    async seek(frame) {
      if (films.length) {
        const n = Math.min(frame, scene.media.count - 1) + 1;
        const url = `${scene.media.film}/${String(n).padStart(5, "0")}.jpg`;
        await Promise.all(films.map((shot) => { shot.src = url; return shot.decode(); }));
      }
      flush(frame / scene.fps);
    },
  };
})();
