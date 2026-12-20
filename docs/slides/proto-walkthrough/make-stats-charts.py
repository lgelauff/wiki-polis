import sys,csv,collections as co,datetime as dt
sys.path.insert(0, sys.argv[1])
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt, flushing_charts as fc
R=sys.argv[2]; OUT=sys.argv[3]
CONV=[("Arbitration Committee","arbcom-8wvzcjefar"),
      ("Blocking experienced users","rvm-blokkeren-ervaren-gebruikers-4rkbikpp5j")]
fc.apply("slides", series=2)
# A: cumulative participants by day since the first response
fig,ax=plt.subplots(figsize=(2.6, 2.2),layout=None)
for name,d in CONV:
    H=list(csv.DictReader(open(f"{R}/{d}/votes-history.csv")))
    t0=min(int(h['created']) for h in H)
    first={}
    for h in sorted(H,key=lambda h:int(h['created'])): first.setdefault(h['pid'],int(h['created']))
    days=sorted((t-t0)/86400000 for t in first.values())
    ax.step([0]+days,[0]+list(range(1,len(days)+1)),where="post",label=name,markevery=10)
ax.set_xlabel("Days since the first response"); ax.set_ylabel("Participants")
ax.set_ylim(0,50); ax.set_xlim(0,21); L=ax.get_lines()
ax.text(0.4,48.3,"Arbitration Committee",color=L[0].get_color(),fontsize=8,ha="left",va="center")
ax.text(12.5,13,"Blocking experienced\nusers",color=L[1].get_color(),fontsize=8,ha="left",va="center")
fig.savefig(f"{OUT}/stats-participants.pdf",bbox_inches="tight")
# B: response split, horizontal stacked bars, n in tick labels
fig,ax=plt.subplots(figsize=(4.2, 1.35),layout=None)
labels=[];rows=[]
for name,d in CONV:
    V=list(csv.DictReader(open(f"{R}/{d}/votes-latest.csv")))
    c=co.Counter(v['vote'] for v in V); n=len(V)
    rows.append([c['-1']/n*100,c['0']/n*100,c['1']/n*100]); labels.append(f"{name}\n(n={n:,})")
cols=[fc.SERIES_ORDER[3],fc.SILVER,fc.SERIES_ORDER[0]]
for i,(lab,col) in enumerate(zip(["Agree","Pass","Disagree"],cols)):
    left=[sum(r[:i]) for r in rows]
    bars=ax.barh(range(len(rows)),[r[i] for r in rows],left=left,color=col,label=lab,height=0.6)
    for b,r in zip(bars,rows):
        if r[i]<15: continue
        ax.text(b.get_x()+b.get_width()/2,b.get_y()+b.get_height()/2,f"{r[i]:.0f}%",ha="center",va="center",color="white",fontsize=7)
ax.set_yticks(range(len(rows)),labels); ax.invert_yaxis(); ax.set_xlim(0,100)
ax.grid(axis="x"); ax.grid(axis="y",visible=False); ax.set_xlabel("Share of responses (%)"); fc.legend_top(ax)
fig.savefig(f"{OUT}/stats-responses.pdf",bbox_inches="tight")
