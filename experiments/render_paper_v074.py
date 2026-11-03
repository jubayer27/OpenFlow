"""Render v0.74 figures and neutral manuscript PDF from the audited Markdown."""
import json
import re
import shutil
import subprocess
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    Image,
    KeepTogether,
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    TableStyle,
)

ROOT = Path(__file__).resolve().parents[1]
OUT = Path('/Users/jubayer/Documents/Codex/2026-10-13/he/outputs/ComputeFlow-v0.74')
PAPER = OUT / 'COMPUTEFLOW_PAPER_v0.74.md'
ASSETS = OUT / 'figures'
ASSETS.mkdir(exist_ok=True)
RECEIPT = json.loads((Path('/Users/jubayer/Documents/Codex/2026-10-13/he/outputs/PILOT_RESULTS.json')).read_text())


def wilson(k, n):
    z = 1.959963984540054
    p = k / n
    d = 1 + z*z/n
    mid = (p + z*z/(2*n))/d
    half = z*((p*(1-p)/n + z*z/(4*n*n))**0.5)/d
    return max(0, mid-half), min(1, mid+half)


def draw_bar_chart(c, data, page_w, page_h):
    c.setFillColor(colors.HexColor('#142B45'))
    c.setFont('Helvetica-Bold', 18)
    c.drawString(48, page_h-48, 'Development pilot: exact-match success')
    c.setFont('Helvetica', 10)
    c.setFillColor(colors.HexColor('#526273'))
    c.drawString(48, page_h-66, '10 paired GSM8K-derived pilot tasks per configuration; descriptive intervals only')
    x0, y0, w, h = 88, 120, page_w-135, page_h-260
    for i in range(6):
        y = y0 + h*i/5
        c.setStrokeColor(colors.HexColor('#D9E1E8'))
        c.line(x0, y, x0+w, y)
        c.setFillColor(colors.HexColor('#536273'))
        c.setFont('Helvetica', 9)
        c.drawRightString(x0-10, y-3, f'{i*20}%')
    c.setStrokeColor(colors.HexColor('#596C7F'))
    c.line(x0, y0, x0, y0+h)
    c.line(x0, y0, x0+w, y0)
    palette = ['#4F78A8', '#4F78A8', '#159A92', '#159A92', '#BB7B36', '#BB7B36']
    for i, row in enumerate(data):
        x = x0 + w*(i+.5)/6
        p = row['successful']/10
        lo, hi = wilson(row['successful'], 10)
        yp = y0+h*p
        c.setStrokeColor(colors.HexColor(palette[i]))
        c.setLineWidth(2)
        c.line(x, y0+h*lo, x, y0+h*hi)
        c.line(x-5, y0+h*lo, x+5, y0+h*lo)
        c.line(x-5, y0+h*hi, x+5, y0+h*hi)
        c.setFillColor(colors.HexColor(palette[i]))
        c.circle(x, yp, 6, fill=1, stroke=0)
        c.setFillColor(colors.HexColor('#142B45'))
        c.setFont('Helvetica-Bold', 10)
        c.drawCentredString(x, yp+13, f"{row['successful']}/10")
        model = ('GPT-OSS / Groq' if 'gpt-oss' in row['model'] else
                 'Lightning / NVIDIA' if 'lightning' in row['model'] else 'Super / NVIDIA')
        c.setFont('Helvetica', 8)
        c.drawCentredString(x, y0-24, model)
        c.drawCentredString(x, y0-37, f"{row['output_allowance']:,}-token cap")
    c.saveState()
    c.translate(24, y0+h/2)
    c.rotate(90)
    c.setFillColor(colors.HexColor('#33485F'))
    c.setFont('Helvetica', 10)
    c.drawCentredString(0, 0, 'Numeric exact-match rate')
    c.restoreState()
    c.setFillColor(colors.HexColor('#7A4B26'))
    c.setFont('Helvetica', 9)
    c.drawString(48, 48, '95% Wilson intervals; n=10 per cell. No multiplicity or power claim.')
    c.showPage()


def draw_token_plot(c, data, page_w, page_h):
    c.setFillColor(colors.HexColor('#142B45'))
    c.setFont('Helvetica-Bold', 18)
    c.drawString(48, page_h-48, 'Pilot outcomes and recorded token use')
    c.setFont('Helvetica', 10)
    c.setFillColor(colors.HexColor('#526273'))
    c.drawString(48, page_h-66, 'Cost estimate is not a verified bill; NVIDIA zero is a configured trial price')
    x0, y0, w, h = 100, 115, page_w-155, page_h-255
    max_x = max(r['mean_total_tokens'] for r in data)*1.18
    for i in range(6):
        x=x0+w*i/5
        c.setStrokeColor(colors.HexColor('#E0E6EC')); c.line(x,y0,x,y0+h)
        c.setFillColor(colors.HexColor('#536273')); c.setFont('Helvetica',9)
        c.drawCentredString(x,y0-17,f'{max_x*i/5:.0f}')
        y=y0+h*i/5
        c.line(x0,y,x0+w,y)
        c.drawRightString(x0-8,y-3,f'{i*20}%')
    c.setStrokeColor(colors.HexColor('#596C7F')); c.line(x0,y0,x0+w,y0); c.line(x0,y0,x0,y0+h)
    palette = ['#4F78A8', '#4F78A8', '#159A92', '#159A92', '#BB7B36', '#BB7B36']
    for i,row in enumerate(data):
        x=x0+w*row['mean_total_tokens']/max_x
        y=y0+h*row['successful']/10
        c.setFillColor(colors.HexColor(palette[i]))
        if row['output_allowance'] == 512:
            c.circle(x,y,6,fill=1,stroke=0)
        else:
            c.rect(x-5,y-5,10,10,fill=1,stroke=0)
    c.setFont('Helvetica',9); c.setFillColor(colors.HexColor('#33485F'))
    c.drawCentredString(x0+w/2,78,'Mean input + output tokens')
    c.saveState();c.translate(30,y0+h/2);c.rotate(90);c.drawCentredString(0,0,'Numeric exact-match rate');c.restoreState()
    c.setFont('Helvetica',8);c.setFillColor(colors.HexColor('#33485F'))
    c.drawCentredString(page_w/2,58,'Blue: GPT-OSS / Groq  |  Teal: Lightning / NVIDIA  |  Orange: Super / NVIDIA')
    c.drawCentredString(page_w/2,46,'Circle: 512-token cap  |  Square: 2,048-token cap  |  Point labels omitted to avoid overlap')
    c.setFillColor(colors.HexColor('#7A4B26')); c.drawString(48,30,'Each plotted point represents 10 tasks; repeats and provider changes are absent.')
    c.showPage()


def draw_regression(c, page_w, page_h):
    c.setFillColor(colors.HexColor('#142B45')); c.setFont('Helvetica-Bold',18)
    c.drawString(48,page_h-48,'NVIDIA-only post-fix regression')
    c.setFillColor(colors.HexColor('#526273')); c.setFont('Helvetica',10)
    c.drawString(48,page_h-66,'Two pilot questions x three hosted models x two output caps = 12 settled actions')
    labels=['GPT-OSS 512','GPT-OSS 2048','Lightning 512','Lightning 2048','Super 512','Super 2048']
    scores=[2,2,1,1,2,2]
    x0,y0,w,h=86,150,page_w-130,page_h-280
    for j in range(3):
        y=y0+h*j/2;c.setStrokeColor(colors.HexColor('#D9E1E8'));c.line(x0,y,x0+w,y)
        c.setFillColor(colors.HexColor('#536273'));c.setFont('Helvetica',9);c.drawRightString(x0-8,y-3,f'{j}/2')
    c.setStrokeColor(colors.HexColor('#596C7F'));c.line(x0,y0,x0,y0+h);c.line(x0,y0,x0+w,y0)
    for i,(label,k) in enumerate(zip(labels,scores)):
        x=x0+w*(i+.5)/6;y=y0+h*k/2
        c.setFillColor(colors.HexColor('#16877F' if 'Lightning' not in label else '#BB7B36'));c.circle(x,y,7,fill=1,stroke=0)
        c.setFont('Helvetica-Bold',10);c.setFillColor(colors.HexColor('#142B45'));c.drawCentredString(x,y+14,f'{k}/2')
        c.saveState();c.translate(x,y0-30);c.rotate(25);c.setFont('Helvetica',8);c.drawCentredString(0,0,label);c.restoreState()
    c.setFillColor(colors.HexColor('#7A4B26'));c.setFont('Helvetica',9)
    c.drawString(48,48,'Smoke/regression evidence only; too few tasks to rank model configurations.')
    c.showPage()


def render_figures():
    source = ROOT/'docs/paper/figures'
    for name in ('01-controller.png','02-data-boundary.png','03-synthetic-comparison.png','04-token-claim-gate-v074.png'):
        shutil.copy2(source/name, ASSETS/name)
    path=OUT/'ComputeFlow-Pilot-Figures-v0.74.pdf'
    page_size=landscape(letter)
    c=canvas.Canvas(str(path),pagesize=page_size)
    c.setTitle('ComputeFlow v0.74 exploratory provider pilot figures')
    w,h=page_size
    table=RECEIPT['table']
    draw_bar_chart(c,table,w,h)
    draw_token_plot(c,table,w,h)
    draw_regression(c,w,h)
    c.save()
    subprocess.run(['pdftoppm','-png','-r','140',str(path),str(ASSETS/'05-live-pilot')],check=True)
    generated=sorted(ASSETS.glob('05-live-pilot-*.png'))
    for i,p in enumerate(generated,1):p.rename(ASSETS/f'0{4+i}-live-pilot-{i}.png')
    return path


styles=getSampleStyleSheet()
styles.add(ParagraphStyle(name='PaperTitle',parent=styles['Title'],fontName='Helvetica-Bold',fontSize=20,leading=25,textColor=colors.HexColor('#122B45'),alignment=TA_CENTER,spaceAfter=12))
styles.add(ParagraphStyle(name='Author',parent=styles['Normal'],fontName='Helvetica',fontSize=10,leading=14,alignment=TA_CENTER,spaceAfter=3))
styles.add(ParagraphStyle(name='Abstract',parent=styles['BodyText'],fontName='Helvetica',fontSize=9,leading=12,backColor=colors.HexColor('#F1F5F9'),borderPadding=8,spaceBefore=4,spaceAfter=10))
styles.add(ParagraphStyle(name='Body',parent=styles['BodyText'],fontName='Times-Roman',fontSize=9.2,leading=12.3,alignment=TA_LEFT,spaceAfter=6))
styles.add(ParagraphStyle(name='H1x',parent=styles['Heading1'],fontName='Helvetica-Bold',fontSize=15,leading=18,textColor=colors.HexColor('#142B45'),spaceBefore=12,spaceAfter=7))
styles.add(ParagraphStyle(name='H2x',parent=styles['Heading2'],fontName='Helvetica-Bold',fontSize=11,leading=14,textColor=colors.HexColor('#235C75'),spaceBefore=9,spaceAfter=5))
styles.add(ParagraphStyle(name='H3x',parent=styles['Heading3'],fontName='Helvetica-Bold',fontSize=9.5,leading=12,spaceBefore=7,spaceAfter=4))
styles.add(ParagraphStyle(name='Small',parent=styles['Body'],fontSize=7.2,leading=9))


def clean_markup(text):
    text = re.sub(r'<mention-[^>]+/>', '', text)
    text = re.sub(r'<callout[^>]*>|</callout>', '', text)
    text = re.sub(r'<[^>]+>', '', text)
    text = text.replace('\\[', '[').replace('\\]', ']')
    text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', text)
    text = re.sub(r'(?<!\*)\*([^*]+)\*(?!\*)', r'<i>\1</i>', text)
    text = re.sub(r'`([^`]+)`', r'<font name="Courier">\1</font>', text)
    text = re.sub(r'\[([^]]+)\]\((https?://[^)]+)\)', r'<link href="\2" color="#235C75">\1</link>', text)
    text = text.replace('&', '&amp;')
    text = text.replace('—','&#8212;').replace('–','&#8211;').replace('’','&#8217;').replace('“','&#8220;').replace('”','&#8221;')
    text = text.replace('λ','&#955;').replace('δ','&#948;').replace('×','&#215;').replace('≥','&#8805;').replace('≤','&#8804;')
    return text


def cell(text):
    text=clean_markup(text.strip())
    text=re.sub(r'\\\[([^]]+)\\\]',r'[\1]',text)
    return Paragraph(text,styles['Small'])


def render_manuscript():
    lines=PAPER.read_text().splitlines(); story=[]; i=0
    title=''
    while i<len(lines):
        line=lines[i].strip()
        if not line: i+=1; continue
        if line.startswith('<callout') or line=='</callout>': i+=1; continue
        if line.startswith('# '):
            title=line[2:].replace('**','')
            story.append(Paragraph(clean_markup(title),styles['PaperTitle']))
            i+=1;continue
        if line.startswith('## Working title'):
            i+=1
            if i<len(lines):story.append(Paragraph(clean_markup(lines[i].replace('**','')),styles['PaperTitle']))
            i+=1;continue
        if line.startswith(('## Author', '**Author:**', '**Affiliation:**', '**Target venue:**')):
            story.append(Paragraph(clean_markup(line.replace('**','')),styles['Author']));i+=1;continue
        if line.startswith('|'):
            rows=[]
            while i<len(lines) and lines[i].strip().startswith('|'):
                raw=[part.strip() for part in lines[i].strip().strip('|').split('|')]
                if raw and not all(re.fullmatch(r':?-{3,}:?',part) for part in raw):
                    rows.append([cell(part) for part in raw])
                i+=1
            if rows:
                widths=[72,45,86,76,50,182]
                widths=widths if len(rows[0])==6 else [(letter[0]-1.4*inch)/len(rows[0])]*len(rows[0])
                table=LongTable(rows,colWidths=widths,repeatRows=1,hAlign='LEFT')
                table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#DFEAF2')),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#BCC9D4')),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),4),('RIGHTPADDING',(0,0),(-1,-1),4),('TOPPADDING',(0,0),(-1,-1),3),('BOTTOMPADDING',(0,0),(-1,-1),3)]))
                story.extend([table,Spacer(1,8)])
            continue
        if line.startswith('<table'):
            rows=[]
            while i<len(lines) and '</table>' not in lines[i]:
                for tr in re.findall(r'<tr>(.*?)</tr>',lines[i]):
                    cells=re.findall(r'<td>(.*?)</td>',tr)
                    if cells:rows.append([cell(x) for x in cells])
                i+=1
            if i<len(lines):
                for tr in re.findall(r'<tr>(.*?)</tr>',lines[i]):
                    cells=re.findall(r'<td>(.*?)</td>',tr)
                    if cells:rows.append([cell(x) for x in cells])
                i+=1
            if rows:
                widths=[(letter[0]-1.4*inch)/len(rows[0])]*len(rows[0])
                table=LongTable(rows,colWidths=widths,repeatRows=1,hAlign='LEFT')
                table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#DFEAF2')),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#BCC9D4')),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),4),('RIGHTPADDING',(0,0),(-1,-1),4),('TOPPADDING',(0,0),(-1,-1),3),('BOTTOMPADDING',(0,0),(-1,-1),3)]))
                story.extend([table,Spacer(1,8)])
            continue
        if line.startswith('**Figure '):
            caption=Paragraph(clean_markup(line),styles['Body'])
            j=i+1
            while j<len(lines) and not lines[j].strip():j+=1
            match=re.match(r'!\[[^]]*\]\(([^)]+)\)',lines[j].strip()) if j<len(lines) else None
            if match:
                imgpath=ASSETS/Path(match.group(1)).name
                if imgpath.exists():
                    img=Image(str(imgpath));img._restrictSize(6.3*inch,4.55*inch)
                    story.extend([KeepTogether([caption,Spacer(1,4),img,Spacer(1,8)])])
                    i=j+1
                    continue
        image_match=re.match(r'!\[[^]]*\]\(([^)]+)\)',line)
        if image_match:
            name=Path(image_match.group(1)).name
            imgpath=ASSETS/name
            if imgpath.exists():
                img=Image(str(imgpath));img._restrictSize(6.3*inch,4.0*inch);story.extend([img,Spacer(1,6)])
            i+=1;continue
        if line.startswith('#'):
            level=len(line)-len(line.lstrip('#'))
            content=clean_markup(line[level:].strip())
            style='H1x' if level==1 else 'H2x' if level==2 else 'H3x'
            story.append(Paragraph(content,styles[style]));i+=1;continue
        if line.startswith('```'):
            block=[];i+=1
            while i<len(lines) and not lines[i].startswith('```'):block.append(lines[i]);i+=1
            story.append(Paragraph('<br/>'.join(clean_markup(x).replace(' ','&nbsp;') for x in block),styles['Small']));i+=1;continue
        if line.startswith('$$'):
            formula=[]
            if line!='$$':formula.append(line[2:])
            i+=1
            while i<len(lines) and '$$' not in lines[i]:formula.append(lines[i]);i+=1
            i+=1
            raw=' '.join(formula).replace('\\widehat{J}','J').replace('\\lambda','lambda').replace('\\mathrm{','').replace('}','').replace('{','')
            story.append(Paragraph('<b>Equation:</b> '+clean_markup(raw),styles['Body']));continue
        if line.startswith('>'):
            line=line.lstrip('> ')
        if line.startswith('- '):
            line='&#8226; '+line[2:]
        story.append(Paragraph(clean_markup(line),styles['Body']))
        i+=1
    def footer(c,doc):
        c.saveState();c.setFont('Helvetica',7);c.setFillColor(colors.HexColor('#65788B'))
        c.drawString(.7*inch,.38*inch,'ComputeFlow v0.74 | Venue-neutral internal draft | No confirmatory results')
        c.drawRightString(letter[0]-.7*inch,.38*inch,str(doc.page));c.restoreState()
    path=OUT/'COMPUTEFLOW_PAPER_v0.74.pdf'
    SimpleDocTemplate(str(path),pagesize=letter,rightMargin=.7*inch,leftMargin=.7*inch,topMargin=.6*inch,bottomMargin=.65*inch,title='ComputeFlow: Observation-Driven Resource Orchestration for Cost-Aware LLM Inference',author='Md Jubayer Islam').build(story,onFirstPage=footer,onLaterPages=footer)
    return path


if __name__=='__main__':
    figures=render_figures()
    paper=render_manuscript()
    subprocess.run(['pdftoppm','-f','1','-l','3','-png','-r','90',str(paper),str(OUT/'paper-preview')],check=True,stdout=subprocess.DEVNULL)
    print(json.dumps({'paper_pdf':str(paper),'figures_pdf':str(figures),'page_previews':[str(p) for p in sorted(OUT.glob('paper-preview-*.png'))]},indent=2))
