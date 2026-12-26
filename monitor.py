"""Read-only House of CB stock watcher. No checkout or cart writes."""
import argparse, json, os, re, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from cryptography.fernet import Fernet
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent
LENGTH_PATTERN = r'^(regular\s*length|(?:\+?\s*(?:5\s*cm|2\s*[\x22″]))?\s*longer(?:\s*length)?)$'

def now(): return datetime.now(timezone.utc).isoformat()

def read_json(path, default):
    return json.loads(path.read_text()) if path.exists() else default

def write_json(path, data):
    tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(data,indent=2)+'\n'); tmp.replace(path)

def variant_key(item,cup,length):
    c='bigger' if cup and 'bigger' in cup.lower() else 'regular' if cup else 'n/a'
    l='longer' if length and 'longer' in length.lower() else 'regular' if length else 'n/a'
    return '|'.join([item['url'],item['size'],c,l])

def classify(chosen,add_ok,out_ok):
    if chosen and all(v=='true' for v in chosen.values()) and add_ok!=out_ok:
        return 'available' if add_ok else 'out'
    return None

def apply_results(previous,rows):
    state=dict(previous); alerts=[]
    for row in rows:
        key=row.get('key')
        if key is None or row['status']=='unverified': continue
        old=state.get(key,{}).get('status')
        if row['status']=='available' and old!='available': alerts.append(row)
        state[key]={'status':row['status'],'verified_at':row['checked_at']}
    return state,alerts

def option_choices(buttons, pattern, preference):
    matching=[b for b in buttons if re.search(pattern,b,re.I)]
    if preference=='any': return matching or [None]
    if preference=='regular_if_offered':
        if not matching:return [None]
        preference='regular'
    exact=[b for b in matching if preference.lower() in b.lower()]
    if not exact: raise ValueError(f'Requested option {preference} not present')
    return exact

def scan_item(context,item):
    page=context.new_page(); rows=[]; name=item['label']
    try:
        page.goto(item['url'],wait_until='domcontentloaded',timeout=40000)
        size=page.get_by_role('button',name=f"Size {item['size']}",exact=True)
        size.wait_for(state='visible',timeout=18000)
        reject=page.get_by_role('button',name=re.compile(r'^reject$',re.I))
        name=page.get_by_role('heading',level=1).first.inner_text(timeout=8000).strip()
        main=page.get_by_role('main')
        buttons=main.get_by_role('button').all()
        labels=[]
        for b in buttons:
            label=b.get_attribute('aria-label') or b.inner_text(timeout=3000)
            if label: labels.append(label.strip())
        cups=option_choices(labels,r'^(regular|bigger)\s*cup',item['cup'])
        lengths=option_choices(labels,LENGTH_PATTERN,item['length'])
        def close_notice():
            # Cookie consent can appear after the initial page load or on a retry.
            if reject.count() and reject.first.is_visible():
                reject.first.click(timeout=2500)
                reject.first.wait_for(state='hidden',timeout=3000)
            x=page.get_by_role('button',name='Close general pop up',exact=True)
            if x.count() and x.first.is_visible(): 
                x.first.click(timeout=2500)
                x.first.wait_for(state='hidden',timeout=3000)
        def option(label):
            return main.get_by_role('button',name=label,exact=True)
        def choose(label):
            if label is None:return
            deadline=time.monotonic()+12
            last_error=None
            while time.monotonic()<deadline:
                try:
                    close_notice()
                    x=option(label)
                    if x.count()==1 and x.is_visible():
                        if x.get_attribute('aria-pressed',timeout=1500)=='true': return
                        # Center the selected control so the sticky header does not
                        # intercept Playwright's default scroll-and-click.
                        x.evaluate("(el) => el.scrollIntoView({block: 'center', inline: 'center'})")
                        try:
                            x.click(timeout=2000)
                        except Exception:
                            # A normal keyboard activation is an accessible fallback.
                            # Never force-click, and never treat interaction as proof of stock.
                            close_notice()
                            if x.get_attribute('aria-pressed',timeout=1000)!='true' and x.is_visible() and x.is_enabled():
                                x.press('Space',timeout=2000)
                        time.sleep(.6)
                    else:time.sleep(.25)
                except Exception as e:
                    last_error=str(e)
                    time.sleep(.25)
            raise RuntimeError(f'Could not select {label}: {last_error or "selection not confirmed"}')
        def settled_status(selected):
            # Require the exact selection and two consecutive stable UI reads.
            time.sleep(2.0); last=None; repeats=0; deadline=time.monotonic()+10
            evidence={}
            while time.monotonic()<deadline:
                try:
                    close_notice()
                    chosen={x:option(x).get_attribute('aria-pressed',timeout=1000) if option(x).count()==1 else None for x in selected if x}
                    add=main.get_by_role('button',name=re.compile(r'^add to bag$',re.I))
                    out=main.get_by_role('button',name=re.compile(r'^out of stock$',re.I))
                    add_ok=add.count()==1 and add.is_visible() and add.is_enabled()
                    out_ok=out.count()==1 and out.is_visible() and not out.is_enabled()
                    evidence={'selected':chosen,'add_to_bag_enabled':add_ok,'out_of_stock_disabled':out_ok}
                    candidate=classify(chosen,add_ok,out_ok)
                    repeats=repeats+1 if candidate is not None and candidate==last else 0; last=candidate
                    if repeats>=2:return candidate,evidence
                except Exception as e:
                    evidence={'error':str(e)[:300]};last=None;repeats=0
                time.sleep(.5)
            return 'unverified',evidence
        for cup in cups:
            for length in lengths:
                row=dict(name=name,url=item['url'],size=item['size'],cup=cup,length=length,key=variant_key(item,cup,length),checked_at=now())
                try:
                    choose(f"Size {item['size']}");choose(cup);choose(length)
                    row['status'],row['evidence']=settled_status([f"Size {item['size']}",cup,length])
                except Exception as e:row.update(status='unverified',error=str(e)[:500])
                rows.append(row)
    except Exception as e:
        rows.append(dict(name=name,url=item['url'],size=item['size'],status='unverified',checked_at=now(),error=str(e)[:500]))
    finally:page.close()
    return rows

def notify_push(message, title='House of CB stock alert'):
    topic=os.environ.get('NTFY_TOPIC','').strip()
    if not topic or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',topic):
        raise RuntimeError('Missing or invalid NTFY_TOPIC repository secret')
    payload=json.dumps({'topic':topic,'title':title,'message':message,'priority':4}).encode()
    request=urllib.request.Request('https://ntfy.sh',data=payload,headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(request,timeout=20) as response:
            if response.status!=200: raise RuntimeError('ntfy did not accept notification')
    except Exception:
        raise RuntimeError('ntfy notification failed; check topic and connectivity') from None

def format_alert(row):
    return f"House of CB restock: {row['name']} | {row['size']} | {row.get('cup') or 'standard cup'} | {row.get('length') or 'standard length'}\n{row['url']}"

def load_config():
    cfg=json.loads(os.environ['WATCH_CONFIG'])
    f=Fernet(cfg['state_key'].encode('ascii'))
    items=[]
    extra=json.loads(os.environ.get('WATCH_EXTRA') or '[]')
    excluded=set()
    # Preserve the legacy list format; an object can also exclude products
    # from the original private configuration without modifying its state key.
    if isinstance(extra,dict):
        if set(extra)!={'add','remove'}: raise ValueError('Invalid watchlist changes')
        removed=extra['remove']
        if not isinstance(removed,list) or any(not isinstance(p,str) or not re.fullmatch(r'[a-z0-9-]+',p) for p in removed):
            raise ValueError('Invalid excluded product identifier')
        excluded=set(removed)
        extra=extra['add']
    if not isinstance(extra,list): raise ValueError('Invalid extra watchlist')
    for product,size,cup,length in cfg['items']+extra:
        if not isinstance(product,str) or not re.fullmatch(r'[a-z0-9-]+',product):
            raise ValueError('Invalid product identifier')
        if product in excluded: continue
        if size not in ('XS','S','M','L','L+') or cup not in ('regular','bigger','any') or length not in ('regular','longer','any','regular_if_offered'):
            raise ValueError('Invalid variant')
        url='https://app.houseofcb.com/'+('product?product_id='+product if product.isdigit() else product)
        items.append(dict(url=url,label='House of CB dress',size=size,cup=cup,length='regular_if_offered' if length=='regular' else length))
    if not items or len(items)>100 or len({(i['url'],i['size']) for i in items})!=len(items):
        raise ValueError('Invalid watchlist')
    return f,items

def load_state(f,path):
    if not path.exists():return {}
    return json.loads(f.decrypt(path.read_bytes()))

def save_state(f,path,state):
    temp=path.with_suffix('.tmp')
    temp.write_bytes(f.encrypt(json.dumps(state,separators=(',',':')).encode()))
    temp.replace(path)

def scan_group(items):
    from playwright.sync_api import sync_playwright
    rows=[]
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        context=browser.new_context(locale='en-GB',timezone_id='Europe/London')
        pending=[]
        for item in items:
            result=scan_item(context,item);rows.extend(result)
            if any(r['status']=='unverified' for r in result):pending.append(item)
            time.sleep(.5)
        for item in pending:
            retry=scan_item(context,item)
            if retry and all(r['status']!='unverified' for r in retry):
                rows=[r for r in rows if (r['url'],r['size'])!=(item['url'],item['size'])]+retry
            else:
                for row in retry:
                    if row['status']!='unverified' and row.get('key'):
                        rows=[r for r in rows if r.get('key')!=row['key']]+[row]
        browser.close()
    return rows

def alert_groups(alerts):
    groups={}
    for row in alerts:groups.setdefault(row['url'],[]).append(row)
    chunks=[];message='';batch=[]
    for url,rs in groups.items():
        lines=[f"{r['size']} | {r['cup'] or 'standard cup'} | {r['length'] or 'standard length'}" for r in rs]
        entry=rs[0]['name']+'\n'+'\n'.join(lines)+'\n'+url+'\n\n'
        if message and len((message+entry).encode())>3800:
            chunks.append((message,batch));message='';batch=[]
        message+=entry;batch.extend(rs)
    if batch:chunks.append((message,batch))
    return chunks

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--test-notification',action='store_true')
    parser.add_argument('--diagnostic',action='store_true')
    args=parser.parse_args()
    # No private configuration, product names, URLs, results or exceptions are logged.
    f,items=load_config()
    if args.test_notification:
        notify_push('Your new monitor can send push notifications. This is a test, not a restock.',title='Stock monitor test')
        print('Notification test accepted.');return 0
    path=ROOT/'state.enc'
    prior=load_state(f,path)
    # Two independent browsers reduce duration without excessive simultaneous page loads.
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows=[row for group in pool.map(scan_group,[items[::2],items[1::2]]) for row in group]
    state,alerts=apply_results(prior,rows)
    if not args.diagnostic:
        # Persist verified out-of-stock observations first; only acknowledge available variants after push acceptance.
        pending=dict(state)
        for alert in alerts:
            key=alert['key']
            if key in prior:pending[key]=prior[key]
            else:pending.pop(key,None)
        save_state(f,path,pending)
        for message,batch in alert_groups(alerts):
            notify_push('Availability seen on cloud storefront; UK stock not verified. Please check the product page before buying.\n\n'+message, title='House of CB – possible restock (UK unverified)')
            for alert in batch:pending[alert['key']]=state[alert['key']]
            save_state(f,path,pending)
    print('Stock check completed.')
    print('Variant checks:', len(rows), '; verified:', sum(r['status']!='unverified' for r in rows), '; unverified:', sum(r['status']=='unverified' for r in rows))
    positions={(item['url'],item['size']):n for n,item in enumerate(items,1)}
    issues={}
    for row in rows:
        if row['status']!='unverified':continue
        error=row.get('error','').lower()
        if 'requested option' in error:reason='requested option not found'
        elif 'could not select' in error:reason='selection not confirmed'
        elif 'timeout' in error:reason='page or control timed out'
        elif error:reason='page or control error'
        else:reason='stock button state not confirmed'
        position=positions.get((row['url'],row['size']))
        issues.setdefault(position,set()).add(reason)
    for position,reasons in sorted(issues.items()):
        print(f'Unverified watch entry #{position}: '+', '.join(sorted(reasons)))
    if issues:return 2
    return 0

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception:
        print('Monitor could not complete; check private configuration or service health.')
        sys.exit(1)
