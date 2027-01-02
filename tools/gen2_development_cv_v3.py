"""Research-only grouped development cross-validation; no blind labels.

Inputs are already-verified development examples supplied by the collector.
Session/run groups are held out in full. Shared audio across groups and
timestamp proximity must be resolved by the upstream collector. The results
are not prospective validation or evidence of model readiness.
"""
import collections
import hashlib
import math

from existing_features_and_forest import forest_fit, forest_probability

THRESHOLDS=(0.5,0.6,0.7,0.8,0.9)
FOLDS=3

def select_threshold(examples):
    """Choose a threshold from out-of-group development predictions only.

    Each input is (group, label, features). For a viable choice, mean per-group
    target recall must be at least 90%. Among viable thresholds, minimize mean
    per-group false-positive rates across the non-target classes present. The
    rule is fixed before observing prospective blind data. This is exploratory.
    """
    if not isinstance(examples,(tuple,list)) or not examples:
        raise ValueError('no development examples')
    groups=collections.defaultdict(list);dimension=None
    for row in examples:
        if not isinstance(row,(tuple,list)) or len(row)!=3:raise ValueError('invalid example')
        group,label,features=row
        if (not isinstance(group,str) or not group or label not in ('T','N','O')
            or not isinstance(features,(tuple,list)) or len(features) not in (18,32)
            or any(type(v) not in (int,float) or not math.isfinite(v) for v in features)):
            raise ValueError('invalid example')
        if dimension is None:dimension=len(features)
        if len(features)!=dimension:raise ValueError('mixed feature recipes')
        groups[group].append((label,features))
    if len(groups)<FOLDS:raise ValueError('insufficient development groups')
    if min(sum(any((label=='T')==is_target for label,_ in rows) for rows in groups.values())
           for is_target in (False,True))<3:
        raise ValueError('insufficient groups per development class')
    ordered=sorted(groups,key=lambda k:hashlib.sha256(('gen2-cv-v2:'+k).encode()).digest())
    folds=[[] for _ in range(FOLDS)]
    for i,g in enumerate(ordered):folds[i%FOLDS].append(g)
    predictions=[]
    for held in folds:
        held_set=set(held)
        train=[(label,feature) for g in groups if g not in held_set for label,feature in groups[g]]
        if {label=='T' for label,_ in train}!={False,True}:
            raise ValueError('insufficient development classes in grouped folds')
        forest=forest_fit([feature for _,feature in train],[int(label=='T') for label,_ in train],return_trees=True)
        for g in held:
            for label,feature in groups[g]:
                p=forest_probability(forest,feature)
                if not math.isfinite(p) or not 0<=p<=1:raise ValueError('invalid prediction')
                predictions.append((g,label,p))
    if {label=='T' for _,label,_ in predictions}!={False,True}:
        raise ValueError('insufficient development classes')
    def macro(labelset,threshold):
        by_group=collections.defaultdict(list)
        for group,label,p in predictions:
            if label in labelset:by_group[group].append(p>=threshold)
        if not by_group:return None,0
        return sum(sum(values)/len(values) for values in by_group.values())/len(by_group),len(by_group)
    curves=[]
    for threshold in THRESHOLDS:
        recall,nt=macro({'T'},threshold);noise,nn=macro({'N'},threshold);other,no=macro({'O'},threshold)
        negatives=[value for value in (noise,other) if value is not None]
        if not negatives:raise ValueError('no non-target development groups')
        curves.append({'threshold':threshold,'target_group_mean_recall':recall,'target_groups':nt,
                       'noise_group_mean_false_positive':noise,'noise_groups':nn,
                       'other_dog_group_mean_false_positive':other,'other_dog_groups':no,
                       'non_target_macro_false_positive':sum(negatives)/len(negatives)})
    eligible=[x for x in curves if x['target_group_mean_recall']>=0.9]
    if not eligible:
        return {'state':'no_threshold_meets_rule','threshold':None,'folds':FOLDS,'groups':len(groups),'feature_dimensions':dimension,
                'curves':curves,'selection':'development_group_cv_only',
                'independent_validation':False,'production_ready':False}
    selected=min(eligible,key=lambda x:(x['non_target_macro_false_positive'],-x['target_group_mean_recall'],-x['threshold']))
    return {'state':'threshold_selected','threshold':selected['threshold'],'folds':FOLDS,'groups':len(groups),'feature_dimensions':dimension,
            'curves':curves,'selection':'development_group_cv_only',
            'independent_validation':False,'production_ready':False}
