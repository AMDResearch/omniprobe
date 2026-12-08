import csv,collections,re,sys,statistics
def load(path):
    agg=collections.defaultdict(lambda: collections.defaultdict(list))
    for r in csv.DictReader(open(path)):
        k=re.sub(r'<.*>','',re.sub(r'^void ','',r['Kernel_Name']).split('(')[0])
        agg[k][r['Counter_Name']].append(float(r['Counter_Value']))
    return agg
a=load(sys.argv[1]); b=load(sys.argv[2])
cs=sorted({c for k in a for c in a[k]})
for k in sorted(a):
    for c in cs:
        x=statistics.mean(a[k][c]); y=statistics.mean(b[k][c]) if k in b else float('nan')
        print(f"{k:18s} {c:18s} base/disp={x:12.0f} mod/disp={y:12.0f} change={(y-x)/x*100 if x else float('nan'):+7.2f}%  (n={len(a[k][c])},{len(b[k].get(c,[]))})")
