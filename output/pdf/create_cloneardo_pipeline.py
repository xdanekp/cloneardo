"""Publication schematic, drawn from the current Cloneardo source, not test data."""
from pathlib import Path
import os
import json
import hashlib
import subprocess

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
os.environ['MPLCONFIGDIR'] = str(OUT / '.mplcache')
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, FancyArrowPatch
from matplotlib.lines import Line2D

C = dict(ink='#1d2a2f', muted='#607077', line='#d8e1e4', teal='#087981',
         deletion='#7c3aed', insertion='#45d6a1', inframe='#d4a12d',
         wt='#607077', unknown='#587a98', light='#f5f8fa')
plt.rcParams.update({'font.family':'Arial', 'font.size':7.2, 'svg.fonttype':'none',
                     'pdf.fonttype':42, 'ps.fonttype':42, 'axes.unicode_minus':False})
fig = plt.figure(figsize=(7.2, 5.5), facecolor='white')
ax = fig.add_axes([0,0,1,1]); ax.set_xlim(0,1440); ax.set_ylim(1100,0); ax.axis('off')
texts=[]

def text(x,y,s,size=7.2,color='ink',weight='normal',ha='left',va='center',**kw):
    t=ax.text(x,y,s,fontsize=size,color=C.get(color,color),fontweight=weight,
              ha=ha,va=va,linespacing=1.5,**kw); texts.append(t); return t
def line(x1,y1,x2,y2,color='line',lw=.8,style='-',z=2):
    ax.add_line(Line2D([x1,x2],[y1,y2],color=C.get(color,color),lw=lw,linestyle=style,zorder=z))
def rect(x,y,w,h,fill='white',edge='line',lw=.8,z=1):
    p=Rectangle((x,y),w,h,facecolor=C.get(fill,fill),edgecolor=C.get(edge,edge),lw=lw,zorder=z)
    ax.add_patch(p); return p
def arrow(x1,y1,x2,y2,color='ink',lw=.85,style='-|>',scale=8):
    ax.add_patch(FancyArrowPatch((x1,y1),(x2,y2),arrowstyle=style,
                 mutation_scale=scale,lw=lw,color=C.get(color,color),shrinkA=0,shrinkB=0))
def box(x,y,w,h,title,accent='teal'):
    rect(x,y,w,h);rect(x,y,w,5,accent,accent,lw=0)
    text(x+18,y+31,title,size=8,weight='bold')
def chip(x,y,w,label,color='teal',fill='white',size=6.8):
    rect(x,y,w,36,fill,color,lw=.65);text(x+w/2,y+18,label,size=size,color=color,ha='center')
def seq(x,y,w=180,event=None,color='wt'):
    if event=='del':
        rect(x,y-7,w*.45,14,'#e4e9ec','muted',lw=.5)
        rect(x+w*.59,y-7,w*.41,14,'#e4e9ec','muted',lw=.5)
        line(x+w*.45,y,x+w*.59,y,color,lw=1.6,style=(0,(2,1)))
    elif event=='ins':
        rect(x,y-7,w,14,'#e4e9ec','muted',lw=.5)
        rect(x+w*.47,y-13,w*.09,26,color,color,lw=.4)
    else:rect(x,y-7,w,14,'#e4e9ec','muted',lw=.5)

# Overview: keep numerical thresholds in the methods text.
text(30,48,'A   Clone analysis',size=11,weight='bold')
for x,title in zip([30,385,740,1095], ['Input reads','Read placement','Reading frame','Allele frequencies']):
    box(x,92,315,285,title)
for x in [350,705,1060]:
    arrow(x,234,x+27,234,color='teal',scale=9)

for y,length in [(174,200),(192,240),(210,185)]:
    line(62,y,62+length,y,'muted',lw=1.8)
text(52,274,'Filter FASTQ reads by mean',size=7.1)
text(52,309,'Phred score (default Q7).',size=7.1)

for y in [174,195,216]:
    line(416,y,667,y,'muted',lw=1)
    for x in [443,599]:
        rect(x,y-7,35,14,'#e8f3f3','teal')
text(407,274,'Retain reads with an anchor',size=7.1)
text(407,309,'on each side of the cut.',size=7.1)

for y,event,label,color in [(180,None,'WT-like','wt'),(217,'del','Frameshift','deletion'),(254,'ins','In-frame','inframe')]:
    seq(764,y,101,event,color)
    text(887,y,label,size=7)
text(761,309,'Classify by net indel length.',size=7.1)

left=1121
for frac,color in [(.42,'deletion'),(.34,'insertion'),(.15,'wt'),(.09,'unknown')]:
    width=259*frac
    rect(left,182,width,35,color,'white',lw=.6)
    left+=width
text(1116,274,'Reads assigned to each allele',size=7.1)
text(1116,309,'divided by all accepted reads.',size=7.1)

text(30,461,'B   Target-anchored mapping',size=11,weight='bold')
for x,title in [(30,'1   Locate flanking anchors'),(505,'2   Identify candidate alleles'),(980,'3   Assign reads')]:
    box(x,507,430,449,title)
for x in [467,942]:
    arrow(x,732,x+30,732,color='teal',scale=10)

# Both diagrams use the same reference positions for the anchors and cut.
text(58,602,'Reference',size=7,color='muted')
text(251,602,'Cut',size=7,ha='center')
line(251,622,251,763,'ink',lw=.7,style=(0,(3,3)))
line(62,659,425,659,'ink')
line(62,742,425,742,'muted')
for y in [659,742]:
    for x in [136,319]:
        rect(x,y-9,38,18,'#e8f3f3','teal')
text(58,710,'Read',size=7,color='muted')
line(174,767,174,777,'teal')
line(174,777,319,777,'teal')
line(319,777,319,767,'teal')
text(247,806,'Sequence between anchors',size=6.9,color='teal',ha='center')
text(54,870,'Search outward from the cut until',size=7.4)
text(54,908,'both 20 bp anchors match.',size=7.4)

text(530,602,'Sequences between anchors',size=7,color='muted')
for y,event,label,color in [(656,'del','Deletion','deletion'),(701,'del','Deletion','deletion'),(746,'del','Deletion','deletion'),(791,None,'Reference','wt')]:
    seq(541,y,170,event,color)
    text(750,y,label,size=7.3)
text(529,870,'Recurrent variants and the reference',size=7.4)
text(529,908,'form the candidate set.',size=7.4)

text(1005,602,'Compare each read with the candidates.',size=7.25)
for y,condition,outcome,col in [(679,'One closest match','Assigned','teal'),(766,'Tie or poor fit','Unassigned','unknown')]:
    text(1004,y,condition,size=7.1)
    arrow(1214,y,1244,y,color=col,scale=8)
    text(1263,y,outcome,size=7.2,color=col,weight='bold')
text(1004,870,'Assignment requires a unique match',size=7.4)
text(1004,908,'within the allowed edit distance.',size=7.4)

text(30,1024,'Unassigned reads remain in the allele-frequency denominator.',size=7.6,color='muted')

fig.canvas.draw()
renderer=fig.canvas.get_renderer()
canvas=fig.bbox
for t in texts:
    b=t.get_window_extent(renderer)
    assert b.x0 >= 0 and b.x1 <= canvas.x1 and b.y0 >= 0 and b.y1 <= canvas.y1,t.get_text()
stem=OUT/'cloneardo_pipeline'
fig.savefig(stem.with_suffix('.svg'),facecolor='white')
fig.savefig(stem.with_suffix('.pdf'),facecolor='white',metadata={'Title':'Cloneardo analysis pipeline','Author':'Cloneardo','Subject':'Source-verified schematic; no experimental measurements'})
fig.savefig(stem.with_suffix('.png'),dpi=600,facecolor='white')
fig.savefig(OUT/'cloneardo_pipeline_preview.png',dpi=200,facecolor='white')
sources=['app.py','anchored_engine.py','anchored_results.py','static/styles.css']
(OUT/'cloneardo_pipeline_provenance.json').write_text(json.dumps({
    'git_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
    'source_sha256':{p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in sources},
    'palette':C,'width_inches':7.2,'height_inches':5.5,'png_dpi':600,
    'data':'No experimental data; sequence cartoons, distances and output bars are illustrative.'},indent=2),encoding='utf8')
print('Created SVG, vector PDF, 600-dpi PNG and preview:',OUT)
