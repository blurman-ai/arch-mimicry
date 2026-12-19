"""Independent check of #012 (Claude, 20.12.2026): Poisson with the same offset, covariates and
log1p dose; pooled and with repository fixed effects (within-repo), repo-cluster bootstrap.
FE fit: alpha_g in closed form + Newton on beta (exact Poisson FE MLE, no dummies)."""
import csv, math, sys
import numpy as np
KINDS=("swallowed_error","deep_if","dep_cycle")
rows=[r for r in csv.DictReader(open(sys.argv[1])) if r["attribution_role"]=="direct_agent" and float(r["touched_loc"])>0]
repos=sorted({r["repo_id"] for r in rows}); rmap={k:i for i,k in enumerate(repos)}
G=np.array([rmap[r["repo_id"]] for r in rows]); n=len(rows)
off=np.array([math.log(float(r["added_own_lines"])) for r in rows])
cov=np.array([[math.log(float(r["files_touched"])),math.log(float(r["touched_loc"]))] for r in rows])
dens=np.column_stack([[math.log1p(float(r["density_"+k])) for r in rows] for k in KINDS])
D=np.log1p(np.array([sum(float(r["density_"+k]) for k in KINDS) for r in rows]))
Y={k:np.array([float(r["new_gross_"+k]) for r in rows]) for k in KINDS}
Y["total"]=sum(Y[k] for k in KINDS)
q1,q3=np.percentile(D,25),np.percentile(D,75)
def fit(y,X,g,fe,o):
    k=X.shape[1]; b=np.zeros(k)
    if not fe:
        X=np.hstack([X,np.ones((len(y),1))]); b=np.zeros(k+1); b[-1]=math.log(y.sum()/np.exp(o).sum())
    for it in range(100):
        eta=X@b+o
        if fe:
            ng=g.max()+1
            sy=np.bincount(g,y,ng); se=np.bincount(g,np.exp(eta),ng)
            a=np.full(ng,-50.0); m_=sy>0; a[m_]=np.log(sy[m_])-np.log(se[m_])
            eta=eta+a[g]
        mu=np.exp(np.clip(eta,-50,50))
        grad=X.T@(y-mu)
        if fe:  # profile out alpha: Hessian = X'WX - sum_g (X'w)_g (X'w)_g'/sum_g w
            ng=g.max()+1; sw=np.bincount(g,mu,ng)
            xw=np.column_stack([np.bincount(g,X[:,j]*mu,ng) for j in range(X.shape[1])])
            H=X.T@(X*mu[:,None])-(xw/np.maximum(sw,1e-300)[:,None]).T@xw
        else:
            H=X.T@(X*mu[:,None])
        step=np.linalg.solve(H+1e-10*np.eye(H.shape[0]),grad)
        m=np.max(np.abs(step))
        if m>2: step=step*2/m
        b=b+step
        if not np.all(np.isfinite(b)) or np.max(np.abs(b))>40: raise FloatingPointError('diverged')
        if np.max(np.abs(step))<1e-10: break
    return b[:k]
def stats(idx,g):
    o=off[idx]; out={}
    def safe(f):
        try: return f()
        except (FloatingPointError,OverflowError,np.linalg.LinAlgError): return float('nan')
    for fe in (False,True):
        out[("common",fe)]=safe(lambda: math.exp(fit(Y["total"][idx],np.column_stack([D[idx],cov[idx]]),g,fe,o)[0]*(q3-q1)))
        for j,kd in enumerate(KINDS):
            def one(j=j,kd=kd):
                b=fit(Y[kd][idx],np.column_stack([dens[idx],cov[idx]]),g,fe,o)
                return math.exp(b[j]-np.mean([b[i] for i in range(3) if i!=j]))
            out[(kd,fe)]=safe(one)
    return out
full=stats(np.arange(n),G)
print("rows",n,"repos",len(repos),f"log1p(D) Q1 {q1:.3f} Q3 {q3:.3f}")
B=int(sys.argv[2]) if len(sys.argv)>2 else 0
rng=np.random.default_rng(20261220); by=[np.where(G==i)[0] for i in range(len(repos))]
boot={k:[] for k in full}
for bi in range(B):
    pick=rng.integers(0,len(repos),len(repos))
    idx=np.concatenate([by[p] for p in pick]); g=np.concatenate([np.full(len(by[p]),j) for j,p in enumerate(pick)])
    s=stats(idx,g)
    for k,v in s.items(): boot[k].append(v)
for (name,fe),v in full.items():
    ci=""
    if B:
        a=np.array(boot[(name,fe)]); bad=int(np.sum(~np.isfinite(a))); a=np.sort(a[np.isfinite(a)]); m=len(a)
        ci=f" [{a[int(.025*m)]:.2f}; {a[int(.975*m)-1]:.2f}] failed {bad}/{B}"
    print(f"{'within-repo FE' if fe else 'pooled       '} {name:16s} RR {v:.2f}{ci}")
