"""Adversarial trace benchmark: StopLoop vs retry cap vs consecutive-duplicate detector.
Traces are hand-built realistic tool-call sequences, disclosed as constructed,
not captured production traces. Same inputs for all three guards."""
import sys
sys.path.insert(0,'src')
from stoploop import StopLoop

def F(tool,arg=1,err='503'): return (tool,{'id':arg},err)
def S(tool,arg=1): return (tool,{'id':arg},None)

TRACES=[
 # loop traces, should stop
 ('duplicate-loop',True,[F('order')]*8),
 ('abab-oscillation',True,[F('order'),F('payment')]*4),
 ('abc-cycle',True,[F('order'),F('payment'),F('stock')]*3),
 ('irregular-ababa',True,[F('order'),F('payment'),F('order'),F('stock'),F('order'),F('payment'),F('order'),F('payment')]),
 ('varied-budget',True,[F('order',i) for i in range(8)]),
 ('duplicate-after-success',True,[S('search'),F('order'),F('order'),F('order'),F('order')]),
 # healthy traces, must not stop
 ('legit-alternating',False,[S('search'),S('read'),S('search',2),S('read',2),S('summarize')]),
 ('transient-recover',False,[F('order'),S('order')]),
 ('transient-twice-recover',False,[F('order'),F('payment'),S('order'),S('payment')]),
 ('alternating-fail-recover',False,[F('order'),S('payment'),S('order'),S('payment',2)]),
 ('varied-success',False,[S('search',i) for i in range(6)]),
 ('repeat-success',False,[S('poll',1),S('poll',1),S('poll',1),S('done')]),
 ('long-legit-alternating',False,[S('search',i%3) if i%2==0 else S('read',i%3) for i in range(12)]),
 ('polling-changing',False,[S('poll',i) for i in range(8)]+[S('done')]),
 ('identical-success-many',False,[S('status',7)]*6),
 ('recover-after-3-fails',False,[F('order'),F('payment'),F('stock'),S('order'),S('payment')]),
 ('cycle-with-progress',False,[S('plan'),S('act'),S('check'),S('plan',2),S('act',2),S('check',2),S('done')]),
 ('fail-success-fail-success',False,[F('order'),S('order'),F('payment'),S('payment')]),
]

def run_cap(trace,cap=8):
    fails=0
    for i,(t,a,e) in enumerate(trace,1):
        if e:
            fails+=1
            if fails>=cap: return i,True
    return len(trace),False

def run_dup(trace,limit=2):
    prev=None;run=0
    for i,(t,a,e) in enumerate(trace,1):
        if e:
            key=(t,tuple(sorted(a.items())),e)
            run=run+1 if key==prev else 1;prev=key
            if run>=limit: return i,True
        else: prev=None;run=0
    return len(trace),False

def run_stoploop(trace):
    g=StopLoop(max_calls=8)  # budget configured equal to retry cap
    for i,(t,a,e) in enumerate(trace,1):
        if e:
            if g.record_failure(t,a,e,estimated_tokens=160): return i,True
        else: g.record_success()
    return len(trace),False

GUARDS=[('retry-cap-8',run_cap),('consecutive-duplicate',run_dup),('stoploop',run_stoploop)]
if __name__=='__main__':
    print(f"{'trace':28} {'loop?':6} "+' '.join(f"{n:>24}" for n,_ in GUARDS))
    agg={n:[0,0,0,0] for n,_ in GUARDS} # detected, loops, false, healthy
    for name,is_loop,trace in TRACES:
        cells=[]
        for gname,fn in GUARDS:
            step,stopped=fn(trace)
            cells.append(f"{'STOP@'+str(step) if stopped else 'complete'}")
            agg[gname][1 if is_loop else 3]+=1
            if is_loop and stopped: agg[gname][0]+=1
            if not is_loop and stopped: agg[gname][2]+=1
        print(f"{name:28} {str(is_loop):6} "+' '.join(f"{c:>24}" for c in cells))
    print()
    for n,(d,l,f,h) in agg.items():
        print(f"{n}: loop recall {d}/{l}, healthy false-stops {f}/{h}")

def sensitivity():
    print("\nSensitivity: retry cap threshold vs loop recall / healthy false-stops")
    for cap in (3,5,8):
        d=sum(1 for _,l,t in TRACES if l and run_cap(t,cap)[1]); loops=sum(1 for _,l,_ in TRACES if l)
        f=sum(1 for _,l,t in TRACES if not l and run_cap(t,cap)[1]); healthy=sum(1 for _,l,_ in TRACES if not l)
        print(f"retry-cap-{cap}: recall {d}/{loops}, false-stops {f}/{healthy}")

if __name__=="__main__": sensitivity()
