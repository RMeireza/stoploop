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
 ('varied-budget',True,[F('order',i) for i in range(12)]),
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
    g=StopLoop()  # default budget 12
    for i,(t,a,e) in enumerate(trace,1):
        if e:
            if g.record_failure(t,a,e,estimated_tokens=160): return i,True
        else: g.record_success()
    return len(trace),False

def run_window(trace,window=8,limit=2):
    from collections import Counter
    hist=[]
    for i,(t,a,e) in enumerate(trace,1):
        if e:
            hist.append((t,tuple(sorted(a.items())),e))
            if Counter(hist[-window:])[hist[-1]]>=limit: return i,True
    return len(trace),False

GUARDS=[('retry-cap-8',run_cap),('consecutive-duplicate',run_dup),('sliding-window-counter',run_window),('stoploop',run_stoploop)]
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

def generated(n=200,seed=42,quiet=False):
    import random
    rng=random.Random(seed); tools=['search','read','order','payment','stock','summarize']
    rows=[]
    for i in range(n):
        loop=i%2==0
        if loop:
            k=rng.choice([1,2,2,3]); chosen=rng.sample(tools,k); trace=[F(chosen[j%k],rng.choice([1,1,1,2])) for j in range(8)]
        else:
            trace=[]
            for j in range(rng.randint(3,10)):
                t=rng.choice(tools)
                fail=rng.random()<0.15 and (not trace or trace[-1][2] is None)
                trace.append(F(t,rng.randint(1,3)) if fail else S(t,rng.randint(1,3)))
            if all(e for _,_,e in trace): trace.append(S('done'))
        rows.append((loop,trace))
    if not quiet: print(f"\nGenerated traces n={n} seed={seed} (100 loop, 100 healthy, generator disclosed in code)")
    for name,fn in GUARDS:
        d=sum(1 for l,t in rows if l and fn(t)[1]); f=sum(1 for l,t in rows if not l and fn(t)[1])
        steps=[fn(t)[0] for l,t in rows if l and fn(t)[1]]
        if not quiet: print(f"{name}: recall {d}/100, false-stops {f}/100, median stop step {sorted(steps)[len(steps)//2] if steps else '-'}")
    return {name:(sum(1 for l,t in rows if l and fn(t)[1]),sum(1 for l,t in rows if not l and fn(t)[1])) for name,fn in GUARDS}
if __name__=='__main__': generated()

def overhead(n=10000):
    import time
    g=StopLoop(); times=[]
    for i in range(n):
        start=time.perf_counter(); g.record_failure('order',{'id':i},'503',estimated_tokens=1); times.append((time.perf_counter()-start)*1e6)
    times.sort(); print(f"\noverhead guard-only incl fingerprint, excl span creation: p50 {times[n//2]:.1f}us p95 {times[int(n*.95)]:.1f}us p99 {times[int(n*.99)]:.1f}us, n={n}, warm")
if __name__=='__main__': overhead()

def multiseed():
    print("\nMulti-seed generated totals, seeds 1,7,42,99,123 (500 loop, 500 healthy)")
    tot={}
    for seed in (1,7,42,99,123):
        for k,(d,f) in generated(seed=seed,quiet=True).items():
            a=tot.setdefault(k,[0,0]);a[0]+=d;a[1]+=f
    for k,(d,f) in tot.items(): print(f"{k}: recall {d}/500, false-stops {f}/500")
def differentiators():
    # success-reset: fail, recover, same fail again later. Sliding window without reset trips, StopLoop does not.
    trace=[F('order'),S('order'),F('order'),S('done')]
    print("\nsuccess-reset trace:",'sliding-window',run_window(trace),'stoploop',run_stoploop(trace))
    # budget ladder: varied failures, no fingerprint repeats
    trace=[F('order',i) for i in range(12)]
    print("budget-ladder trace:",'sliding-window',run_window(trace),'stoploop',run_stoploop(trace))
if __name__=='__main__': multiseed(); differentiators()

def ablation():
    print("\nAblation on multi-seed generated traces (500 loop, 500 healthy)")
    import random
    rows=[]
    for seed in (1,7,42,99,123):
        rng=random.Random(seed);tools=['search','read','order','payment','stock','summarize']
        for i in range(200):
            loop=i%2==0
            if loop:
                k=rng.choice([1,2,2,3]);chosen=rng.sample(tools,k);trace=[F(chosen[j%k],rng.choice([1,1,1,2])) for j in range(8)]
            else:
                trace=[]
                for j in range(rng.randint(3,10)):
                    t=rng.choice(tools);fail=rng.random()<0.15 and (not trace or trace[-1][2] is None)
                    trace.append(F(t,rng.randint(1,3)) if fail else S(t,rng.randint(1,3)))
                if all(e for _,_,e in trace):trace.append(S('done'))
            rows.append((loop,trace))
    def make(reset,budget):
        def fn(trace):
            g=StopLoop(max_calls=budget)
            for i,(t,a,e) in enumerate(trace,1):
                if e:
                    if g.record_failure(t,a,e,estimated_tokens=160):return i,True
                elif reset:g.record_success()
                else:g.calls+=1
            return len(trace),False
        return fn
    for name,fn in [('sliding-window',run_window),('no-success-reset',make(False,12)),('no-budget-ladder',make(True,999)),('complete-stoploop',make(True,12))]:
        d=sum(1 for l,t in rows if l and fn(t)[1]);f=sum(1 for l,t in rows if not l and fn(t)[1])
        print(f"{name}: recall {d}/500, false-stops {f}/500, healthy completion {500-f}/500")
if __name__=='__main__': ablation()
