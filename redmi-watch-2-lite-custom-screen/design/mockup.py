#!/usr/bin/env python3
"""Draw a 320x360 mockup of the planned face (Utility layout, sun times card,
battery ring). Positions and sizes were measured from Utility's preview.

Usage: python3 design/mockup.py [OUT.png]     (default: design/mockup.png)
Needs the MiSans fonts: run design/fetch_fonts.sh first.
"""
import math, os, sys
from PIL import Image, ImageDraw, ImageFont
HERE=os.path.dirname(os.path.abspath(__file__))
OUT=sys.argv[1] if len(sys.argv)>1 else os.path.join(HERE,'mockup.png')
K=3; W,H=320*K,360*K
M=os.path.join(HERE,'fonts','MiSansLatin-')
MAP={'Regular':'Regular','Medium':'Medium','SemiBold':'Demibold','Bold':'Demibold'}
def f(w,s): return ImageFont.truetype(M+MAP[w]+'.woff2', round(s*K))
im=Image.new('RGBA',(W,H),(0,0,0,255)); d=ImageDraw.Draw(im)
def s(*v): return [x*K for x in v]
AMB=(255,183,30); AMB_D=(92,64,14); GREY=(38,38,40)

# time + date + weather (same as Utility)
def ink(text,font,x0,y0):  # put the ink bbox top-left at (x0,y0)
    bb=d.textbbox((0,0),text,font=font); d.text((x0*K-bb[0],y0*K-bb[1]),text,font=font,fill='white')
def ink_c(text,font,cx,y0):  # centre ink horizontally on cx
    bb=d.textbbox((0,0),text,font=font); d.text((cx*K-(bb[0]+bb[2])/2,y0*K-bb[1]),text,font=font,fill='white')
# time: each digit is MiSans Medium scaled into the exact box Utility uses
TF=ImageFont.truetype(M+'Medium.woff2',400)
def glyph_into(ch,box):
    g=Image.new('L',(400,500),0); gd=ImageDraw.Draw(g); gd.text((40,0),ch,font=TF,fill=255)
    g=g.crop(g.getbbox()); x0,y0,x1,y1=box
    g=g.resize(((x1-x0)*K,(y1-y0)*K),Image.LANCZOS)
    im.paste(Image.new('RGBA',g.size,'white'),(x0*K,y0*K),g)
for ch,box in [('0',(22,13,75,100)),('8',(85,13,139,100)),('1',(189,16,218,100)),('6',(239,15,294,100))]:
    glyph_into(ch,box)
for y in (28,71): d.ellipse(s(152,y,166,y+14),fill='white')
ink('06 TUE',f('Bold',21),24,116)
# cloud+rain icon
cx,cy=226,123
for (x,y,r) in [(cx,cy,7),(cx+9,cy-4,9),(cx+18,cy,7)]: d.ellipse(s(x-r,y-r,x+r,y+r),fill='white')
d.rectangle(s(cx-7,cy,cx+25,cy+7),fill='white')
for i in range(3): d.line(s(cx+i*8-2,cy+11,cx+i*8-5,cy+17),fill=(120,180,255),width=2*K)
ink('26°',f('Bold',21),260,116)

# sun card (replaces steps)
d.rounded_rectangle(s(10,150,310,262),radius=16*K,fill=AMB_D)
def sunicon(x,y,up,k=1.0):
    # horizon line, half sun, rays, arrow (up = sunrise); y is the horizon
    d.line(s(x-16*k,y,x+16*k,y),fill=AMB,width=round(2*k*K))
    d.pieslice(s(x-10*k,y-10*k,x+10*k,y+10*k),180,360,fill=AMB)
    for a in range(200,341,35):
        r=math.radians(a); d.line(s(x+14*k*math.cos(r),y+14*k*math.sin(r),x+19*k*math.cos(r),y+19*k*math.sin(r)),fill=AMB,width=round(2*k*K))
    ay=y-24*k
    if up: d.polygon(s(x,ay-6*k,x-5*k,ay+1*k,x+5*k,ay+1*k),fill=AMB)
    else:  d.polygon(s(x,ay+1*k,x-5*k,ay-6*k,x+5*k,ay-6*k),fill=AMB)
# card 150..262: left half holds two rows [icon time], right half empty
# times use fixed character slots (like the watch's digit images) so columns line up
TT=f('Bold',28); K_ICON=1.0
rows=[('06:42',True),('17:51',False)]
def ink_w(ch): bb=d.textbbox((0,0),ch,font=TT); return (bb[2]-bb[0])/K
DW=max(ink_w(c) for c in '0123456789')-0.5          # digit slot width
CW=ink_w(':')+1                                     # colon slot width
slots=[DW,DW,CW,DW,DW]; tw=sum(slots)
iw=38*K_ICON; gap=8; x_start=max(24,85-(iw+gap+tw)/2)
for rowc,(t_,up) in zip((184,228),rows):
    sunicon(x_start+iw/2,rowc+15*K_ICON,up,K_ICON)
    x=x_start+iw+gap
    for ch,w in zip(t_,slots):
        bb=d.textbbox((0,0),ch,font=TT)
        # centre glyph ink in its slot; digits share one baseline (ink of '0')
        b0=d.textbbox((0,0),'0',font=TT)
        d.text(((x+w/2)*K-(bb[0]+bb[2])/2,rowc*K-(b0[1]+b0[3])/2),ch,font=TT,fill='white')
        x+=w

# bottom circles: positions/sizes measured from Utility (90px circles, cy=313)
for x0 in (7,115,224): d.ellipse(s(x0,268,x0+90,358),fill=GREY)
def shape_into(draw_fn,box):
    # draw a shape on a 200x200 canvas, crop to its ink, scale into box
    g=Image.new('L',(200,200),0); draw_fn(ImageDraw.Draw(g)); g=g.crop(g.getbbox())
    x0,y0,x1,y1=box; g=g.resize(((x1-x0)*K,(y1-y0)*K),Image.LANCZOS)
    im.paste(Image.new('RGBA',g.size,'white'),(x0*K,y0*K),g)
def flame(g):
    def drop(cx,cy,r,tip,fill):  # circle + tangent lines to a tip above
        d0=cy-tip; ang=math.asin(r/d0)
        tx=r*math.cos(ang); ty=r*math.sin(ang)
        g.ellipse((cx-r,cy-r,cx+r,cy+r),fill=fill)
        g.polygon([(cx,tip),(cx-tx,cy-ty),(cx+tx,cy-ty)],fill=fill)
    drop(100,130,62,5,255)
    drop(100,158,26,95,0)
def heart(g):
    g.ellipse((10,10,105,105),fill=255); g.ellipse((95,10,190,105),fill=255); g.polygon([(14,78),(186,78),(100,175)],fill=255)
shape_into(flame,(37,288,63,316))
shape_into(heart,(255,291,284,317))
NF=f('Bold',21)
def num_into(text,box):  # MiSans number scaled to Utility's ink height, centred in box
    x0,y0,x1,y1=box; bb=d.textbbox((0,0),text,font=NF); h=bb[3]-bb[1]
    ft=ImageFont.truetype(NF.path,round(NF.size*(y1-y0)*K/h)); bb=d.textbbox((0,0),text,font=ft)
    d.text(((x0+x1)/2*K-(bb[0]+bb[2])/2,y0*K-bb[1]),text,font=ft,fill='white')
num_into('600',(32,327,69,343))
num_into('102',(252,327,286,343))
# battery ring 80% in the middle circle
x,cy=160,313; R=39
d.arc(s(x-R,cy-R,x+R,cy+R),0,360,fill=(70,70,70),width=6*K)
d.arc(s(x-R,cy-R,x+R,cy+R),-90,-90+0.80*360,fill=(90,210,110),width=6*K)
d.rounded_rectangle(s(x-11,287,x+9,298),radius=2*K,outline='white',width=2*K); d.rectangle(s(x+9,290,x+12,295),fill='white'); d.rectangle(s(x-8,290,x+3,295),fill='white')
d.text(s(x,318),'80%',font=f('Bold',21),fill='white',anchor='mm')

mock=im.resize((320,360),Image.LANCZOS)
# rounded screen corners (radius fitted to the watch's screen outline)
mask=Image.new('L',(W,H),0); ImageDraw.Draw(mask).rounded_rectangle((0,0,W-1,H-1),radius=44*K,fill=255)
mock.putalpha(mask.resize((320,360),Image.LANCZOS))
mock.save(OUT)
print('wrote',OUT)
