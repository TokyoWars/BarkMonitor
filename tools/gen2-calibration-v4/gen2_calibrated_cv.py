"""Exploratory group-only calibration. Never reads prospective or blind labels.

Thresholds are derived from out-of-fold development scores. A conservative
research gate limits group-mean noise and other-dog false positives to 10%.
The gate cannot establish target identity or authorize deployment.
"""
from collections import defaultdict
import hashlib
import math
from existing_features_and_forest import forest_fit, forest_probability

FOLDS = 3
MIN_RECALL = 0.9
MAX_FALSE_POSITIVE = 0.1

def select_threshold(examples):
    groups = defaultdict(list)
    dimension = None
    for group, label, features in examples:
        if (not isinstance(group, str) or not group or label not in ('T','N','O')
            or not isinstance(features, (tuple,list)) or len(features) != 32
            or any(type(x) not in (int,float) or not math.isfinite(x) for x in features)):
            raise ValueError('invalid development example')
        dimension = len(features)
        groups[group].append((label, features))
    if min((sum(any((label=='T')==kind for label,_ in rows) for rows in groups.values())
            for kind in (True,False)), default=0) < FOLDS:
        raise ValueError('insufficient groups per class')
    ordered=sorted(groups,key=lambda g:hashlib.sha256(('gen2-cv-v2:'+g).encode()).digest())
    predictions=[]
    for fold in range(FOLDS):
        held=set(ordered[fold::FOLDS])
        train=[(y,x) for g in ordered if g not in held for y,x in groups[g]]
        if {y=='T' for y,_ in train}!={True,False}:
            raise ValueError('insufficient training classes')
        forest=forest_fit([x for _,x in train],[int(y=='T') for y,_ in train],return_trees=True)
        for g in held:
            for label,features in groups[g]:
                p=forest_probability(forest,features)
                if not math.isfinite(p) or not 0<=p<=1: raise ValueError('invalid probability')
                predictions.append((g,label,p))
    def macro(label, threshold):
        values=defaultdict(list)
        for g,y,p in predictions:
            if y==label: values[g].append(p>=threshold)
        if not values:return None,0
        return sum(sum(v)/len(v) for v in values.values())/len(values),len(values)
    # Include every distinct observed score, including scores below 0.5.
    curves=[]
    for threshold in sorted({0.0,1.0}|{p for _,_,p in predictions}):
        recall,nt=macro('T',threshold);noise,nn=macro('N',threshold);other,no=macro('O',threshold)
        if recall is None or (noise is None and other is None):continue
        curves.append({'threshold':threshold,'target_recall':recall,'noise_false_positive':noise,
                       'other_dog_false_positive':other})
    viable=[c for c in curves if c['target_recall']>=MIN_RECALL and
            all(c[k] is None or c[k]<=MAX_FALSE_POSITIVE
                for k in ('noise_false_positive','other_dog_false_positive'))]
    def cost(c):
        fp=[c[k] for k in ('noise_false_positive','other_dog_false_positive') if c[k] is not None]
        return (sum(fp)/len(fp),-c['target_recall'],-c['threshold'])
    selected=min(viable,key=cost) if viable else None
    return {'state':'threshold_selected' if selected else 'no_threshold_meets_rule',
            'threshold':selected['threshold'] if selected else None,'selected':selected,
            'folds':FOLDS,'groups':len(groups),'feature_dimensions':dimension,
            'target_groups':nt,'noise_groups':nn,'other_dog_groups':no,
            'thresholds_evaluated':len(curves),'minimum_target_recall':MIN_RECALL,
            'maximum_group_false_positive':MAX_FALSE_POSITIVE,
            'selection':'development_group_cv_only','independent_validation':False,
            'production_ready':False}
