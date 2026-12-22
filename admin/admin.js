'use strict'
const $=s=>document.querySelector(s)
const names={go:'Go',plus:'Plus',pro100:'Pro 100',pro200:'Pro 200',pro500:'Pro 500'}
const art={go:'outline',plus:'sky',pro100:'duo',pro200:'solid',pro500:'onyx'}
const types={created:'新订单',paid:'已收款',review:'待核对',new:'新售后'}
const amount=v=>v==null?'待定价':'¥'+(v/100).toFixed(2)
const stamp=v=>new Date(v*1000).toLocaleString('zh-CN',{hour12:false})
const methodName=v=>v==='wechat'?'微信支付':'支付宝'
let bearer='',account='',revision,dirty=false,saving=false,serial=0,delay,expiry
let currentView='business',orderCursor=null,orderPages=1,orderLoading=false,orderNumber=''
function out(){
 bearer='';account='';revision=null;dirty=false;serial++;orderPages=1;orderCursor=null;orderLoading=false
 clearTimeout(delay);clearTimeout(expiry);stopAlerts();clearTickets()
 if($('#orderDialog').open)$('#orderDialog').close()
 if($('#prefs').open)$('#prefs').close()
 $('#entry').hidden=false;$('#desk').hidden=true;$('#accountBar').hidden=true
 for(const id of ['prices','orders','stats','checks','feedback','msg','warning','revision','shopState','operator','orderBody','shopPrice','mail'])$('#'+id).replaceChildren()
 $('#pass').value='';$('#pass').type='password';$('#reveal').setAttribute('aria-pressed','false');$('#reveal').setAttribute('aria-label','显示口令')
 $('#orderOnly').checked=false;$('#ticketOnly').checked=false
 $('#query').value='';$('#orderState').value='';$('#shopLink').hidden=true;$('#shopLink').removeAttribute('href')
 $('#priceCaption').textContent='个人订阅 · 月价';$('#pause').checked=false;$('#moreOrders').hidden=true;$('#pass').focus()
}
async function api(path,data){
 const h={'Content-Type':'application/json','X-Relay':'1'},session=bearer
 if(session)h.Authorization='Bearer '+session
 const res=await fetch('/manage/'+path,{cache:'no-store',headers:h,method:data?'POST':'GET',body:data?JSON.stringify(data):undefined,signal:AbortSignal.timeout(30000)})
 const r=await res.json()
 if(session!==bearer)throw Error('登录状态已变更')
 if(res.status===401)out()
 if(!res.ok)throw Error(r.error||'操作失败，请重新尝试。')
 return r
}
function error(e){
 const msg=e instanceof TypeError||e instanceof SyntaxError||e.name==='TimeoutError'?'服务连接失败，请稍后重试。':e.message
 $(bearer?'#msg':'#warning').textContent=msg
}
function append(parent,tag,str,cls=''){
 const n=document.createElement(tag);n.textContent=str;n.className=cls;parent.append(n);return n
}
function tagRow(row,item){
 if(!item.notice)return
 row.classList.add('fresh')
 row.dataset.alert=item.notice.id
 append(row,'span',types[item.notice.kind]||'未读','freshTag')
}
function empty(parent,text,icon){
 const el=append(parent,'div','','empty')
 const img=append(el,'img','');img.src='/console/'+icon+'.webp';img.alt=''
 append(el,'span',text)
}
function fill(c){
 $('#prices').innerHTML=Object.entries(names).map(([key,title])=>'<label class="price '+(key==='plus'?'chosen':'')+'">'+
  '<span class="planName"><img src="/console/'+art[key]+'.webp" alt="" width="30" height="30">'+title+'</span>'+
  '<span class="tag '+(key==='plus'?'open':'')+'">'+(key==='plus'?'商城可选':'暂不支持')+'</span>'+
  '<span class="field"><span>¥</span><input aria-label="'+title+' 月价" inputmode="decimal" data-price="'+key+'" maxlength="8" placeholder="未定价" value="'+(c.prices[key]==null?'':(c.prices[key]/100).toFixed(2))+'"></span></label>').join('')
 $('#pause').checked=c.paused;revision=c.revision;dirty=false
}
function showConfig(r,reset){
 const c=r.catalog
 if(r.shopUrl){$('#shopLink').href=r.shopUrl;$('#shopLink').hidden=false}
 if(reset||(!dirty&&revision!==c.revision))fill(c)
 const conflict=dirty&&revision!==c.revision
 $('#revision').textContent=conflict?'其他管理员已更新，请重新载入':dirty?'有未保存的修改':r.lastEdit?'已保存 · '+stamp(r.lastEdit):'尚未定价'
 const state=$('#shopState');state.className='tag '+(c.open?'open':'hold')
 state.textContent=c.open?'可收款':c.paused?'已暂停':'未开放收款'
 $('#shopPrice').textContent=amount(c.prices.plus)
 $('#priceCaption').textContent='已定价 '+Object.values(c.prices).filter(v=>v!=null).length+' / 5'
 const list=$('#checks');list.replaceChildren()
 const conditions=[
 ['Plus 售价',c.prices.plus?null:'待填写'],['服务地区与销售授权',r.authorized?null:'待核实'],
 ['网站域名',r.issues.origin],['售后联系方式',c.contact?null:'待填写'],
 ['授权与交付渠道',r.issues.supplier],['微信支付',r.issues.wechat],['支付宝',r.issues.alipay],
 ['收款开关',r.live?null:'未启用']]
 for(const [name,issue] of conditions){
  const el=append(list,'div',name,'check');append(el,'small',issue||'已配置',issue?'':'ok')
 }
 const board=$('#stats');board.replaceChildren()
 for(const [k,v] of [['订单总数',r.stats.total],['退款前入账',amount(r.stats.revenue)],['待核对',r.stats.attention]])
  append(append(board,'div',k),'b',v)
}
function openOrder(item,states){
 const body=$('#orderBody');body.replaceChildren()
 const rows=[['订单号',item.oid],['商品','ChatGPT Plus · 1 个月'],['订单金额',amount(item.fen)],['接收账号',item.masked],
             ['支付渠道',methodName(item.channel)],['订单状态',states[item.status]],['下单时间',stamp(item.created)],
             ['收款确认',item.paid?stamp(item.paid):'尚未确认']]
 if(item.note)rows.push(['处理说明',item.note])
 for(const [label,value] of rows){append(body,'dt',label);append(body,'dd',value)}
 orderNumber=item.oid;$('#copyOrder').textContent='复制订单号';$('#orderDialog').showModal()
 if(item.notice)markSeen('orders',item.notice.id).catch(error)
}
function showOrders(r,more){
 const filter=$('#orderState')
 if(filter.options.length===1)for(const [key,label] of Object.entries(r.states))filter.add(new Option(label,key))
 const list=$('#orders')
 if(!more){list.replaceChildren();orderPages=1}else orderPages++
 if(!r.orders.length&&!more)empty(list,$('#orderOnly').checked?'没有符合条件的未读订单':$('#query').value||filter.value?'没有符合条件的订单':'还没有订阅订单','outline')
 for(const item of r.orders){
  const row=append(list,'button','','row')
  const id=append(row,'span',item.oid,'identity')
  append(id,'small',stamp(item.created))
  append(row,'span',item.masked)
  const total=append(row,'span',amount(item.fen),'sum');append(total,'small',methodName(item.channel))
  const status=append(row,'span','','statusCell')
  append(status,'span',r.states[item.status],'tag '+(item.status==='review'?'risk':item.paid?'open':''))
  tagRow(row,item)
  append(row,'span','查看详情 →','detailLink')
  row.onclick=()=>openOrder(item,r.states)
 }
 orderCursor=r.next;$('#moreOrders').hidden=!orderCursor
}
async function refresh(prices=false,more=false,background=false){
 if(!bearer||background&&(orderLoading||saving))return
 const seq=++serial
 const q=$('#query').value.trim()
 const invalid=!/^[a-fA-FsSdD0-9]{0,26}$/.test(q)
 if(invalid&&currentView==='ledger'){
  orderLoading=false;$('#msg').textContent='请检查订单号，只输入订单编号或其中的片段。';return
 }
 const filter=new URLSearchParams({q:invalid?'':q,state:$('#orderState').value,unread:$('#orderOnly').checked})
 if(more&&orderCursor)filter.set('before',orderCursor)
 orderLoading=true
 try{
  const r=await api('overview?'+filter)
  if(!bearer||seq!==serial)return
  if(!background)$('#msg').textContent=''
  showConfig(r,prices)
  if(!background||orderPages===1&&!$('#orderDialog').open&&!$('#orders').contains(document.activeElement))showOrders(r,more)
 }finally{if(seq===serial)orderLoading=false}
}
function navigate(view,clearFilters=false){
 currentView=view;$('#msg').textContent=''
 for(const btn of document.querySelectorAll('nav [data-view]')){
  const active=btn.dataset.view===view;btn.setAttribute('aria-pressed',String(active));$('#'+btn.dataset.view).hidden=!active
 }
 if(clearFilters&&view==='ledger'){$('#orderOnly').checked=true;$('#query').value='';$('#orderState').value=''}
 if(clearFilters&&view==='inbox'){$('#ticketOnly').checked=true;$('#state').value=''}
 if(view==='inbox')restartList()
 else refresh().catch(error)
}
for(const btn of document.querySelectorAll('nav [data-view]'))btn.onclick=()=>navigate(btn.dataset.view)
$('#reveal').onclick=()=>{
 const show=$('#pass').type==='password'
 $('#pass').type=show?'text':'password';$('#reveal').setAttribute('aria-pressed',String(show))
 $('#reveal').setAttribute('aria-label',show?'隐藏口令':'显示口令')
}
$('#signin').onsubmit=async e=>{
 e.preventDefault()
 if($('#login').disabled)return
 const password=$('#pass').value.trim()
 $('#pass').value='';$('#warning').textContent=''
 if($('#pass').type==='text')$('#reveal').click()
 if(password.length<30){$('#warning').textContent='请输入完整管理口令。';$('#pass').focus();return}
 $('#login').disabled=true
 try{
  const auth=await api('login',{password})
  bearer=auth.access;account=auth.user;$('#operator').textContent=auth.label
  expiry=setTimeout(()=>{out();$('#warning').textContent='登录已过期，请重新登录。'},auth.expiresIn*1000)
  $('#entry').hidden=true;$('#desk').hidden=false;$('#accountBar').hidden=false
  navigate('business');$('#deskTitle').focus({preventScroll:true});startAlerts()
 }catch(e){error(e)}
 finally{$('#login').disabled=false}
}
$('#logout').onclick=async()=>{try{await api('logout',{})}catch{}finally{out()}}
$('#settings').oninput=()=>{dirty=true;$('#feedback').textContent='';$('#revision').textContent='有未保存的修改'}
$('#restore').onclick=()=>{if(!saving&&(!dirty||confirm('放弃尚未保存的修改并重新载入？'))){$('#feedback').textContent='';refresh(true).catch(error)}}
$('#settings').onsubmit=async ev=>{
 ev.preventDefault()
 if(saving||!bearer||!revision)return
 const prices={},msg=$('#feedback')
 msg.className='alert'
 for(const el of document.querySelectorAll('[data-price]')){
  const v=el.value.trim()
  if(v&&(!/^\d{1,5}(\.\d{1,2})?$/.test(v)||+v===0)){
   msg.textContent='请填写 0.01 至 99999.99 的月价，最多两位小数。也可以留空。';el.focus();return
  }
  prices[el.dataset.price]=v?Math.round(Number(v)*100):null
 }
 saving=true;$('#settings').querySelectorAll('input,button').forEach(x=>x.disabled=true)
 try{
  const c=await api('settings',{revision,prices,paused:$('#pause').checked})
  if(!bearer)return
  fill(c);msg.className='';msg.textContent='已保存，商城将在 5 秒内更新。'
  await refresh()
 }catch(e){msg.textContent=e.message}
 finally{saving=false;$('#settings').querySelectorAll('input,button').forEach(x=>x.disabled=false)}
}

$('#reload').onclick=()=>refresh().catch(error)
$('#moreOrders').onclick=()=>{if(!orderLoading)refresh(false,true).catch(error)}
$('#query').oninput=()=>{clearTimeout(delay);delay=setTimeout(()=>refresh().catch(error),300)}
$('#orderOnly').onchange=$('#orderState').onchange=()=>refresh().catch(error)
$('#orderClose').onclick=()=>$('#orderDialog').close()
$('#orderDialog').onclose=()=>{orderNumber='';$('#orderBody').replaceChildren();if(bearer&&currentView==='ledger')refresh().catch(error)}
$('#copyOrder').onclick=async()=>{
 try{await navigator.clipboard.writeText(orderNumber);$('#copyOrder').textContent='已复制'}
 catch{$('#copyOrder').textContent='请手动复制上方订单号'}
}
window.addEventListener('beforeunload',event=>{
 if(bearer&&dirty){event.preventDefault();event.returnValue=''}
})
