"""Extracted RC72 acoustic features and binary random forest for offline research."""
import math

def audio_features(samples):
    if len(samples)<24000: return None
    x=[sum(samples[i:i+6])/6 for i in range(0,len(samples)-5,6)]
    mean=sum(x)/len(x); x=[v-mean for v in x]; energy=sum(v*v for v in x)
    if energy<=1e-12: return None
    f=[sum(x[i]*x[i-l] for i in range(l,len(x)))/energy for l in (1,2,3,4,6,8,12,16,24,32,48,64)]
    rms=[math.sqrt(sum(v*v for v in x[i:i+320])/320) for i in range(0,len(x)-319,320)]
    peak=max(rms,default=0)
    if not peak: return None
    normalized=sorted(v/peak for v in rms)
    f.extend(normalized[int((len(normalized)-1)*q)] for q in (.1,.25,.5,.75,.9))
    f.append(sum(v>.25 for v in normalized)/len(normalized))
    return f

def forest_fit(xs,ys,return_trees=False):
    import random
    rng=random.Random(183); d=len(xs[0]); classes=[[i for i,y in enumerate(ys) if y==c] for c in (0,1)]
    def impurity(n,k): return 2*k*(n-k)/n if n else 0
    def tree(idx,depth):
        n=len(idx); k=sum(ys[i] for i in idx); prob=k/n
        if depth>=5 or n<8 or k in (0,n): return prob
        best=None; score=impurity(n,k)
        for j in rng.sample(range(d),max(1,int(math.sqrt(d)))):
            values=sorted(set(xs[i][j] for i in idx))
            for q in (.2,.4,.6,.8):
                if len(values)<2: continue
                pos=min(len(values)-2,int(q*(len(values)-1))); t=(values[pos]+values[pos+1])/2
                left=[i for i in idx if xs[i][j]<=t]; right=[i for i in idx if xs[i][j]>t]
                if min(len(left),len(right))<3: continue
                s=impurity(len(left),sum(ys[i] for i in left))+impurity(len(right),sum(ys[i] for i in right))
                if s<score-1e-9: score=s; best=(j,t,left,right)
        if best is None:return prob
        j,t,left,right=best;return (j,t,tree(left,depth+1),tree(right,depth+1))
    trees=[tree([rng.choice(c) for c in classes for _ in range(min(500,max(map(len,classes))))],0) for _ in range(24)]
    if return_trees: return trees
    return lambda x:forest_probability(trees,x)>=.9

def forest_probability(trees,x):
    def predict(t):
        while isinstance(t,(tuple,list)):
            j,v,l,r=t; t=l if x[j]<=v else r
        return t
    return sum(predict(t) for t in trees)/len(trees)
