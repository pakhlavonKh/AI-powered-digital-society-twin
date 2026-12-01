"""Matched full-catalog and independent-shortlist comparison, without LLM ranking leakage."""
import statistics
from .method_a_engine import MethodConfig,run
from .method_b_v2 import shortlist

def choice_codes(envelope): return [x.program_code for x in envelope.choices]
def compare_pairs(left,right):
    if len(left)!=len(right): raise ValueError('candidate counts differ')
    pairs=[];missing=0
    for a,b in zip(left,right):
        if a.candidate_id!=b.candidate_id or a.cohort_id!=b.cohort_id: raise ValueError('candidate identity mismatch')
        if a.status=='failed' or b.status=='failed': missing+=1;continue
        aa=choice_codes(a);bb=choice_codes(b)
        if aa and bb:pairs.append((aa,bb))
    return {'requested':len(left),'failed':missing,'comparable_nonempty':len(pairs),'first_choice_agreement':sum(a[0]==b[0] for a,b in pairs)/len(pairs) if pairs else None,'mean_top3_overlap':statistics.mean(len(set(a[:3])&set(b[:3]))/3 for a,b in pairs) if pairs else None,'mean_top5_overlap':statistics.mean(len(set(a[:5])&set(b[:5]))/5 for a,b in pairs) if pairs else None,'mean_jaccard':statistics.mean(len(set(a)&set(b))/len(set(a)|set(b)) for a,b in pairs) if pairs else None}

def evaluate(cohort,programs,scenario,full,*,size=30,seed=42):
    lookup={x['feature'].program_code:x for x in programs};matched=[];retained=[];empty=0;shortlist_lengths=[]
    if len(full)!=len(cohort.candidates): raise ValueError('full results mismatch')
    for c,a in zip(cohort.candidates,full):
        if c.candidate_id!=a.candidate_id: raise ValueError('candidate mismatch')
        shared,selected,sid=shortlist(c,programs,scenario,size=size,seed=seed)
        subset=[lookup[x['program']['program_code']] for x in selected];shortlist_lengths.append(len(subset))
        choices=choice_codes(a);allowed={x['feature'].program_code for x in subset}
        if choices:retained.append({'first':int(choices[0] in allowed),'top3':len(set(choices[:3])&allowed)/min(3,len(choices)),'top5':len(set(choices[:5])&allowed)/min(5,len(choices)),'top24':len(set(choices[:24])&allowed)/min(24,len(choices))})
        if not subset:empty+=1;continue
        single=cohort.model_copy(update={'manifest':cohort.manifest.model_copy(update={'size':1}),'candidates':(c,)})
        ranked,_,_=run(single,subset,scenario,MethodConfig(restriction_policy='exclude_specialist'))
        matched.append((a,ranked[0]))
    return {'requested':len(cohort.candidates),'empty_shortlists':empty,'mean_shortlist_size':statistics.mean(shortlist_lengths) if shortlist_lengths else None,'full_nonempty':len(retained),'full_first_retained':statistics.mean(x['first'] for x in retained) if retained else None,'full_top3_retained':statistics.mean(x['top3'] for x in retained) if retained else None,'full_top5_retained':statistics.mean(x['top5'] for x in retained) if retained else None,'full_top24_retained':statistics.mean(x['top24'] for x in retained) if retained else None,'a1_vs_a2':compare_pairs([x[0] for x in matched],[x[1] for x in matched])}
