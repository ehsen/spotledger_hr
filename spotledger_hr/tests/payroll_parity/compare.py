import csv,glob,collections,sys
pre=sys.argv[1] if len(sys.argv)>1 else 'new'
tot=0
for f in sorted(glob.glob(f'/home/ehsen/erpnext-docker-bfi/payroll_parity/{pre}_2026_*.csv')):
    rows=list(csv.DictReader(open(f)))
    bad=[r for r in rows if abs(float(r['diff']))>0.5]
    slips=set(r['slip'] for r in rows); badslips=set(r['slip'] for r in bad)
    print(f.split('/')[-1],'slips',len(slips),'with diff',len(badslips),'lines diff',len(bad))
    for r in bad[:25]: print('   ',r['employee'],r['structure'],r['section'],r['component'],r['posted'],'->',r['recalc'])
