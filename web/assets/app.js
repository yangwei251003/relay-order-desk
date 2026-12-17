const $ = s => document.querySelector(s)
const root = $('#main'), detail = $('#detail')
const modes = {normal:'正常交付',timeout:'超时后查单',reject:'拒单后退款',mismatch:'回执对象不符'}
const transient = new Set(['paid','buying','unknown','refunding'])
let shop, sku = 'credit', qty = 10, target = 'org-a', mode = 'normal', current, poll, nonce, pending = false
const amount = cents => '¥' + (cents/100).toFixed(2)
const date = s => new Date(s*1000).toLocaleDateString('zh-CN')
const time = s => new Date(s*1000).toLocaleTimeString('zh-CN',{hour12:false})
const product = key => shop.products.find(p=>p.id===key)
const option = (id,text,v) => '<option value="'+id+'" '+(id===v?'selected':'')+'>'+text+'</option>'
const options = (obj,v) => Object.entries(obj).map(([k,label])=>option(k,label,v)).join('')
const dest = r => shop.targets[r.sku][r.grant?.target||r.target] || '凭证自领'
const pair = (k,v) => '<div class="split"><span>'+k+'</span><b>'+v+'</b></div>'
const badge = r => '<div class="pill '+r.status+'">'+shop.status[r.status]+'</div>'
const icon = path => '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="'+path+'"/></svg>'
const arrow = icon('M4 12h16m-6-6 6 6-6 6')
const clip = icon('M5 4h10v3M5 4v12h3m1-8h11v13H9z')
const head=(title,note,extra='')=>'<div class="heading"><div><h1>'+title+'</h1><p>'+note+'</p></div>'+extra+'</div>'
function art(){
 let lines=''
 for(let i=0;i<56;i++){
    const x=149+i*2, y=184-i*1.3
    lines+='<path d="M'+x+' '+(y+40)+' C'+(210+i*2)+' '+(111-i*1.9)+' '+(245+i*2)+' '+(234-i*4.4)+' '+(273+i*2)+' '+(72-i*2.1)+' S'+(403+i)+' '+(93+i*2)+' 466 '+(53+i*2)+'"/>'
 }
 return '<svg viewBox="0 0 400 176" preserveAspectRatio="none" fill="none" aria-hidden="true"><g stroke="#c6ebad" stroke-width=".85">'+lines+'</g><circle cx="341" cy="51" r="17" fill="#ff7852"/><path d="M0 153H145" stroke="#87ae94" opacity=".4" stroke-dasharray="3 4"/></svg>'
}
async function request(path,body){
 const r=await fetch('/api/'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Relay-Lab':'1'},body:JSON.stringify(body)})
 const d=await r.json()
 if(!r.ok)throw Error(d.error||'请求未完成')
 return d
}
function message(text){
 if(detail.open){let el=$('#notice'); if(el)el.textContent=text;return}
 const el=$('#toast'); el.textContent=text; el.style.display='block'
 clearTimeout(message.timer); message.timer=setTimeout(()=>el.style.display='none',3100)
}
function heading(text){return '<div class="split"><h2 id="dialogtitle">'+text+'</h2><button class="close" data-a="close" aria-label="关闭">×</button></div>'}
function show(html){
 detail.innerHTML=html+'<div role="status" id="notice" class="tip"></div>'
 if(!detail.open)detail.showModal()
}
function rows(orders){
 if(!orders.length)return '<div class="empty">还没有测试订单。<a href="#shop">去测试商城下单 →</a></div>'
 return '<div class="list">'+orders.map(o=>'<button class="row" data-view="'+o.id+'"><div><b>'+product(o.sku).name+' · '+o.qty+' '+product(o.sku).unit+'</b><small>'+date(o.created)+' '+time(o.created)+'</small></div><div class="targetname">'+dest(o)+'<small class="mono">'+o.id+'</small></div><strong>'+amount(o.cents)+'</strong>'+badge(o)+'<span class="chev">›</span></button>').join('')+'</div>'
}
function checkout(){
 const prod=product(sku), c=qty*prod.price, voucher=target==='voucher', credit=sku==='credit'
 const group = shop.products.map(p=>'<button class="group '+(p.id===sku?'selected':'')+'" data-sku="'+p.id+'" aria-pressed="'+(p.id===sku)+'"><span class="icon">'+icon(p.id==='credit'?'M12 3 2 8l10 5 10-5-10-5ZM2 12l10 5 10-5M2 16l10 5 10-5':'M8 7l-5 5 5 5m8-10 5 5-5 5M14 4l-4 16')+'</span><span><b>'+p.name+'</b><small>'+(p.id==='credit'?'增加组织测试点数':'延长个人测试期限')+'</small></span><i class="mark"></i></button>').reverse().join('')
 const tiers=prod.values.map(i=>'<button class="tier '+(qty===i?'selected':'')+'" data-qty="'+i+'" aria-pressed="'+(qty===i)+'"><b>'+i+'<span>'+prod.unit+'</span></b><small>'+amount(i*prod.price)+'</small></button>').join('')
 const label = voucher?'付款后生成一次性测试凭证，可在本浏览器的订单详情选择接收账号。':credit?'模拟直充到所选 API 组织，测试点数会累加。':'模拟订阅绑定到所选个人账号，已有期限会顺延。'
 root.innerHTML=head('自助充值','用虚构账号测试付款、采购和交付。无需填写任何真实资料。','<label class="mode">测试场景<select id="mode">'+options(modes,mode)+'</select></label>')+
 '<div class="layout"><section class="panel"><div class="subhead"><span class="step">01</span><h2>选择服务</h2></div><div class="groups">'+group+
 '</div><hr><div class="subhead"><span class="step">02</span><h2>'+(credit?'选择额度':'选择时长')+'</h2></div><div class="tiers">'+tiers+
 '</div><hr><div class="subhead"><span class="step">03</span><h2>交付方式</h2></div><div class="tabs"><button data-way="direct" aria-pressed="'+!voucher+'">直接充入账号</button><button data-way="voucher" aria-pressed="'+voucher+'">凭证自领</button></div>'+
 (voucher?'':'<label class="target"><span>'+(credit?'目标测试组织':'目标测试账号')+'</span><select id="target">'+options(shop.targets[sku],target)+'</select></label>')+
 '<p class="tip">'+label+'</p></section><aside class="ticket"><div class="art">'+art()+'<span>RELAY &nbsp; / &nbsp; SANDBOX</span><h2>'+prod.name+'</h2><p>'+(credit?'API CREDITS':'SUBSCRIPTION')+' &nbsp;·&nbsp; '+qty+(credit?' PTS':' DAYS')+'</p></div><div class="details">'+
 pair('商品规格',qty+' '+prod.unit)+pair('交付对象',voucher?'凭证自领':shop.targets[sku][target])+pair('履约场景',modes[mode])+
 '</div><div class="cut"></div><div class="payzone"><div class="money">模拟支付金额<strong>'+amount(c)+'</strong></div><button class="primary full" data-a="start">确认订单 '+arrow+'</button><div class="sidenote">测试价格 · 不会扣款或开通官方服务</div></div></aside></div>'+
 (shop.orders.length?'<section class="panel recent"><div class="split"><h2>最近订单</h2><a class="link" href="#orders">查看全部 →</a></div>'+rows(shop.orders.slice(0,3))+'</section>':'')
}
function render(){
 const view=['#orders','#accounts'].includes(location.hash)?location.hash:'#shop'
 document.querySelectorAll('nav a').forEach(a=>{if(a.hash===view)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current')})
 if(view==='#shop')return checkout()
 if(view==='#orders'){
   root.innerHTML=head('我的订单','本浏览器最近 100 笔测试订单。点击任意一笔查看支付和采购记录。','<button data-a="refresh">刷新订单</button>')+
   '<section class="panel"><div class="split"><h2>订单流水</h2><select aria-label="筛选订单状态" id="filter"><option value="">全部状态</option>'+options(shop.status,'')+'</select></div><div id="entries">'+rows(shop.orders)+'</div></section>'
   return
 }
 let items=''
 for(const [kind,targets] of Object.entries(shop.targets))for(const [id,name] of Object.entries(targets)){
    const g=shop.accounts[id]
    const balance=kind==='credit'?(g?.balance||0)+' 点':(g?.expires?date(g.expires)+' 到期':'未开通')
    items+='<section class="panel"><div class="split"><span class="eyebrow">'+(kind==='credit'?'API ORGANIZATION':'PERSONAL ACCOUNT')+'</span><div class="pill">模拟</div></div><h2>'+name+'</h2><strong>'+balance+'</strong><hr><div class="split"><span>'+product(kind).name+'</span>'+(g?'<button class="link" data-view="'+g.oid+'">最近入账 →</button>':'<a class="link" href="#shop">前往商城</a>')+'</div></section>'
 }
 root.innerHTML=head('测试账户','仅展示本浏览器的本地测试记录，和 OpenAI 官方账号没有关联。','<button data-a="refresh">刷新权益</button>')+'<div class="accounts">'+items+'</div>'
}
async function refresh(){
 shop=await request('shop')
 if(shop.sandbox!==true)throw Error('未能确认沙箱状态')
 render()
}
function present(o){
 clearTimeout(poll)
 current=o
 const prod=product(o.sku), open=o.status==='pending', ready=o.status==='ready'
 const desc=pair('测试商品',prod.name+' · '+o.qty+' '+prod.unit)+pair('交付对象',dest(o))+pair('订单号',o.id)
 let body=heading(open?'模拟收银台':'订单详情')+'<div class="money">'+badge(o)+'<strong>'+amount(o.cents)+'</strong></div><div class="box">'+desc+(o.receipt?pair('模拟采购回执',o.receipt):'')+(o.refund?pair('退款编号',o.refund):'')+'</div>'
 if(open){
   body+='<p>场景为「'+modes[o.mode]+'」。确认后本机会生成一条签名支付通知，不涉及真实交易。</p><div class="actions"><button data-a="cancel">取消订单</button><button class="primary" data-a="pay">模拟付款 '+amount(o.cents)+'</button></div>'
 }else{
   if(ready)body+='<h3>一次性测试凭证</h3><code>'+o.code+'</code><div class="box"><label>选择领取账号<select id="receiver">'+options(shop.targets[o.sku])+'</select></label><div class="actions"><button data-a="copy">复制凭证</button><button class="primary" data-a="claim">确认领取</button></div></div>'
   if(o.grant)body+='<div class="box">'+pair(o.sku==='credit'?'入账后测试点数':'本次续期至',o.grant.expires?date(o.grant.expires):o.grant.balance+' 点')+'<small>本地模拟结果，不是官方到账凭证。</small></div>'
   body+='<div class="trace">'+o.timeline.map(e=>'<section><time>'+time(e.timestamp)+'</time><b>'+shop.status[e.status]+'</b><small>'+e.note+'</small></section>').join('')+'</div>'
   if(o.status==='review')body+='<p>请先核对目标账号和原始采购回执。系统不会自动重复采购或错误发放。</p>'
   if(o.payment && !transient.has(o.status))body+='<div class="split"><button data-a="repeat" class="link">测试重复支付通知</button>'+(ready?'<button class="link" data-a="cancel">退回测试款</button>':o.grant?'<button data-a="accounts" class="link">查看测试账户 →</button>':'')+'</div>'
   if(transient.has(o.status))body+='<p>后台正在处理，关闭后可在「我的订单」继续查看。</p>'
 }
 show(body)
 if(transient.has(o.status))poll=setTimeout(async()=>{
    try{
      const next=await request('orders/'+o.id)
      if(!detail.open||current?.id!==o.id)return
      present(next)
      if(!transient.has(next.status))await refresh()
    }catch(e){message('暂时无法查单，请稍后从我的订单重新查看。')}
 },450)
}
async function perform(b){
 const action=b.dataset.a
 if(action==='close'){detail.close();return}
 if(action==='refresh'){await refresh();return}
 if(action==='accounts'){detail.close();location.hash='accounts';return}
 if(action==='copy'){await navigator.clipboard.writeText(current.code);message('已复制，仅在此测试订单中有效。');return}
 if(action==='start'){
    nonce??=crypto.randomUUID()
    const o=await request('orders',{nonce,sku,qty,target,mode})
    nonce=null;present(o);await refresh();return
 }
 if(b.dataset.view){present(await request('orders/'+b.dataset.view));return}
 if(action&&current){
    const o=await request('orders/'+current.id+'/'+(action==='repeat'?'pay':action),action==='claim'?{code:current.code,target:$('#receiver').value}:{})
    if(detail.open)present(o)
    if(o.notification==='duplicate')message('重复通知已忽略，未重复采购或发货。')
    await refresh()
    return
 }
 if(b.dataset.sku){
   sku=b.dataset.sku;qty=product(sku).values[0]
   if(target!=='voucher')target=Object.keys(shop.targets[sku])[0]
 }else if(b.dataset.qty)qty=Number(b.dataset.qty)
 else if(b.dataset.way)target=b.dataset.way==='voucher'?'voucher':Object.keys(shop.targets[sku])[0]
 else return
 nonce=null;checkout()
}
document.addEventListener('click',async ev=>{
 const b=ev.target.closest('button')
 if(!b||pending||b.id==='help')return
 pending=true;b.disabled=true
 try{await perform(b)}catch(e){message(e.message)}finally{pending=false;b.disabled=false}
})
root.addEventListener('change',e=>{
 const id=e.target.id,v=e.target.value
 if(id==='filter'){$('#entries').innerHTML=rows(shop.orders.filter(o=>!v||o.status===v));return}
 if(id==='mode')mode=v
 if(id==='target')target=v
 nonce=null;checkout()
})
$('#help').onclick=()=>show(heading('如何测试')+'<div class="info"><b>01 · 直接到账</b>选择组织点数或订阅天数，确认目标后模拟付款。详情页自动展示回执。</div><div class="info"><b>02 · 凭证领取</b>从订单里选定目标并核销一次性测试凭证。领取前可测试退款。</div><div class="info"><b>03 · 异常验证</b>切换场景观察超时查单、拒单退款和账号不匹配。到账后可重复通知验证幂等。</div><p>订单绑定本机浏览器 Cookie，保留 7 天。清除 Cookie 会失去历史订单的访问权限。系统不接受真实凭据或资金。</p>')
detail.onclose=()=>{clearTimeout(poll);current=null;refresh().catch(e=>message(e.message))}
window.addEventListener('hashchange',()=>{refresh().catch(e=>message(e.message));window.scrollTo(0,0)})
setInterval(()=>{if(!detail.open && !pending && shop?.orders.some(o=>transient.has(o.status)) && location.hash!=='#orders')refresh().catch(()=>{})},2300)
refresh().catch(()=>{root.textContent='本地服务未连接，请先运行 app.py，再打开本地测试地址。'})
