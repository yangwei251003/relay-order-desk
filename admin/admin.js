'use strict'
const $=s=>document.querySelector(s)
const names={go:'Go',plus:'Plus',pro100:'Pro 100',pro200:'Pro 200',pro500:'Pro 500'}
const amount=v=>'¥'+(v/100).toFixed(2)
const stamp=v=>new Date(v*1000).toLocaleString('zh-CN',{hour12:false})
let bearer='',revision,dirty=false,saving=false,serial=0
function out(){
 bearer='';dirty=false;serial++;clearTickets()
 $('#entry').hidden=false;$('#desk').hidden=true;$('#logout').hidden=true
 for(const id of ['prices','orders','stats','checks','feedback','msg','warning','revision','shopState'])$('#'+id).replaceChildren()
 $('#query').value='';$('#pass').focus()
}
async function api(path,data){
 const h={'Content-Type':'application/json','X-Relay':'1'}
 if(bearer)h.Authorization='Bearer '+bearer
 const res=await fetch('/manage/'+path,{cache:'no-store',headers:h,method:data?'POST':'GET',body:data?JSON.stringify(data):undefined})
 if(res.status===401)out()
 const r=await res.json()
 if(!res.ok)throw Error(r.error||'操作失败')
 return r
}
function error(e){$(bearer?'#msg':'#warning').textContent=e instanceof TypeError?'服务连接失败，请稍后重试。':e.message}
function append(parent,tag,str,cls=''){
 const n=document.createElement(tag);n.textContent=str;n.className=cls;parent.append(n);return n
}
function fill(c){
 $('#prices').innerHTML=Object.entries(names).map(([key,title])=>'<label class="price"><b>'+title+'</b><span class="tag '+(key==='plus'?'open':'')+'">'+(key==='plus'?'可选套餐':'暂不支持')+'</span><span class="field"><span>¥</span><input aria-label="'+title+' 月价" inputmode="decimal" data-price="'+key+'" maxlength="8" placeholder="未定价" value="'+(c.prices[key]==null?'':(c.prices[key]/100).toFixed(2))+'"></span></label>').join('')
 $('#pause').checked=c.paused;revision=c.revision;dirty=false
}
async function refresh(prices=false){
 if(!bearer)return
 const seq=++serial
 const r=await api('overview?q='+encodeURIComponent($('#query').value.trim()))
 if(!bearer||seq!==serial)return
 const c=r.catalog
 if(r.shopUrl)$('#shopLink').href=r.shopUrl
 $('#msg').textContent=''
 if(prices||(!dirty&&revision!==c.revision))fill(c)
 const conflict=dirty&&revision!==c.revision
 $('#revision').textContent=conflict?'价格已更新，请重新载入':r.lastEdit?'已保存 · '+stamp(r.lastEdit):'尚未定价'
 const state=$('#shopState');state.className='tag '+(c.open?'open':'hold')
 state.textContent=c.open?'可收款':c.paused?'已暂停':'未开放收款'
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
 for(const [k,v] of [['订单总数',r.stats.total],['支付入账（退款前）',amount(r.stats.revenue)],['待核对',r.stats.attention]])
  append(append(board,'div',k),'b',v)
 const orders=$('#orders');orders.replaceChildren()
 if(!r.orders.length)append(orders,'div',$('#query').value?'未找到对应订单':'暂无订阅订单','empty')
 for(const row of r.orders){
  const el=append(orders,'div','','row')
  append(append(el,'span',row.oid),'small',stamp(row.created))
  append(el,'span',row.masked);append(el,'span',row.channel==='wechat'?'微信支付':'支付宝')
  append(el,'b',amount(row.fen))
  append(append(el,'span',r.states[row.status]),'small',row.note)
 }
}
$('#signin').onsubmit=async e=>{
 e.preventDefault();const password=$('#pass').value;$('#pass').value=''
 try{
  bearer=(await api('login',{password})).access
  $('#entry').hidden=true;$('#desk').hidden=false;$('#logout').hidden=false
  await Promise.all([refresh(true),loadTickets()])
 }catch(e){error(e)}
}
$('#logout').onclick=async()=>{try{await api('logout',{})}finally{out()}}
$('#settings').oninput=()=>{dirty=true;$('#feedback').textContent=''}
$('#restore').onclick=()=>{if(!saving){$('#feedback').textContent='';refresh(true).catch(error)}}
$('#settings').onsubmit=async ev=>{
 ev.preventDefault()
 if(saving||!bearer)return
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
let delay
$('#query').oninput=()=>{clearTimeout(delay);delay=setTimeout(()=>refresh().catch(error),320)}
setInterval(()=>{if(bearer&&!saving&&!document.hidden){refresh().catch(error);if(!$('#case').open)loadTickets().catch(error)}},15000)
