import csv,collections,re,statistics,glob
res=collections.defaultdict(lambda: collections.defaultdict(list))  # kernel -> variant -> per-run median ns
for v in ('base','mod'):
    for f in sorted(glob.glob(f'kt-{v}-*/run_kernel_trace.csv')):
        d=collections.defaultdict(list)
        for r in csv.DictReader(open(f)):
            k=re.sub(r'<.*>','',re.sub(r'^void ','',r['Kernel_Name']).split('(')[0])
            d[k].append(int(r['End_Timestamp'])-int(r['Start_Timestamp']))
        for k,x in d.items(): res[k][v].append(statistics.median(x))
for k in sorted(res):
    b,m=res[k]['base'],res[k]['mod']
    mb,mm=statistics.median(b),statistics.median(m)
    print(f"{k:18s} base median {mb/1000:7.2f} us [runs {min(b)/1000:.2f}-{max(b)/1000:.2f}]  mod median {mm/1000:7.2f} us [runs {min(m)/1000:.2f}-{max(m)/1000:.2f}]  change {(mm-mb)/mb*100:+.2f}%")
