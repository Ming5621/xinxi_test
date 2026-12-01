const $ = (id) => document.getElementById(id);
let csrf = '', page = 1, eventPage = 1, query = '', activeLicense = null, codes = '';
let toastTimer;
function toast(message) { $('toast').textContent = message; $('toast').hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => $('toast').hidden = true, 4500); }
function el(tag, text, className) { const node = document.createElement(tag); if (text != null) node.textContent = text; if (className) node.className = className; return node; }
function date(value) { return new Date(value * 1000).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }); }
async function api(path, options = {}) {
  const response = await fetch(`./api/${path}`, { credentials: 'same-origin', ...options, headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'ExamLicenseAdmin', 'X-CSRF-Token': csrf, ...options.headers } });
  const data = await response.json();
  if (!response.ok) { if (response.status === 401 && path !== 'admin/login') showLogin(); throw new Error(typeof data.detail === 'string' ? data.detail : '输入格式不正确，请检查后重试'); }
  return data;
}
function showLogin() { csrf = ''; $('console').hidden = true; $('login-screen').hidden = false; document.querySelectorAll('dialog[open]').forEach(d => d.close()); codes = ''; $('issued-codes').value = ''; }
async function enter(user) { csrf = user.csrf; $('username').textContent = user.username; $('login-screen').hidden = true; $('console').hidden = false; await refresh(); }
async function refresh() { await Promise.all([loadOverview(), loadLicenses()]); }
async function loadOverview() { const data = await api('admin/overview'); for (const key of ['total','enabled','devices','unused']) $(`stat-${key}`).textContent = data[key]; }
async function loadLicenses() {
  const data = await api(`admin/licenses?page=${page}&q=${encodeURIComponent(query)}`);
  if (page > 1 && !data.items.length) { page--; return loadLicenses(); }
  $('license-count').textContent = `共 ${data.total} 份授权`; $('license-rows').replaceChildren(); $('license-empty').hidden = data.items.length > 0;
  for (const item of data.items) {
    const tr = el('tr'); const customer = el('td'); customer.append(el('strong',item.customer)); if (item.note) customer.append(el('small',item.note));
    const code = el('td'); code.append(el('code', item.hint)); const status = el('td'); status.append(el('span', item.enabled ? '已启用' : '已停用', `status${item.enabled ? '' : ' disabled'}`));
    const operations = el('td'); const actions = el('div',null,'row-actions'); const devices = el('button','设备'); devices.onclick = () => openDevices(item).catch(e => toast(e.message));
    const toggle = el('button',item.enabled ? '停用' : '启用',item.enabled ? 'danger' : '');
    toggle.onclick = async () => { if (!confirm(item.enabled ? '停用后无法再联网激活；已经离线的授权仍可使用。确认停用？' : '确认重新启用此序列码？')) return; toggle.disabled = true; try { await api(`admin/licenses/${item.id}`, { method:'PATCH', body:JSON.stringify({enabled:!item.enabled}) }); await refresh(); toast('授权状态已更新'); } catch(e) { toast(e.message); toggle.disabled = false; } };
    actions.append(devices,toggle); operations.append(actions); tr.append(customer,code,el('td',`${item.used} / ${item.max_devices}`),status,el('td',date(item.created)),operations); $('license-rows').append(tr);
  }
  $('page-label').textContent = `${page} / ${Math.max(1,Math.ceil(data.total/20))} 页`; $('prev').disabled = page <= 1; $('next').disabled = page * 20 >= data.total;
}
const eventNames = { login:'管理员登录',login_failed:'登录失败',license_created:'生成序列码',license_enabled:'启用授权',license_disabled:'停用授权',device_unbound:'解绑设备',activation_failed:'激活失败',activation_success:'激活成功',activation_restored:'恢复授权' };
async function loadEvents() { const data = await api(`admin/events?page=${eventPage}`); $('event-rows').replaceChildren(); for (const item of data.items) { const row = el('tr'); row.append(el('td',date(item.at)),el('td',eventNames[item.action] || item.action),el('td',item.customer || '—'),el('td',item.detail || '—')); $('event-rows').append(row); } if (!data.items.length) { const row = el('tr'); const cell = el('td','暂无记录','empty'); cell.colSpan = 4; row.append(cell); $('event-rows').append(row); } $('events-label').textContent = `${eventPage} / ${Math.max(1,Math.ceil(data.total/30))} 页`; $('events-prev').disabled = eventPage <= 1; $('events-next').disabled = eventPage*30 >= data.total; }
async function openDevices(item) { activeLicense = item; $('devices-title').textContent = `${item.customer} · 绑定设备`; await renderDevices(); $('devices-dialog').showModal(); }
async function renderDevices() { const data = await api(`admin/licenses/${activeLicense.id}/devices`); $('device-list').replaceChildren(); if (!data.items.length) $('device-list').append(el('p','此授权暂未绑定设备。','empty')); for (const device of data.items) { const row = el('div',null,'device'); const info = el('div'); info.append(el('strong',device.name || '未命名教师机'),el('small',`设备指纹 ${device.fingerprint}…`),el('small',`首次激活 ${date(device.created)}`),el('small',`最近激活 ${date(device.last_seen)}`)); const button = el('button','解绑'); button.onclick = async () => { if (!confirm('解绑将释放一个名额。旧电脑离线授权不会自动失效，请确认旧设备已停用。继续解绑？')) return; button.disabled=true; try { await api(`admin/devices/${device.id}`,{method:'DELETE'}); await renderDevices(); await refresh(); toast('设备已解绑'); } catch(e) { toast(e.message); button.disabled=false; } }; row.append(info,button); $('device-list').append(row); } }
$('login-form').onsubmit = async event => { event.preventDefault(); const button = event.submitter; button.disabled=true; $('login-error').textContent=''; const values = Object.fromEntries(new FormData(event.target)); try { const user = await api('admin/login',{method:'POST',body:JSON.stringify(values)}); event.target.password.value=''; await enter(user); } catch(e) { $('login-error').textContent=e.message; } finally { button.disabled=false; } };
$('logout').onclick = async () => { try { await api('admin/logout',{method:'POST'}); showLogin(); } catch(e) { toast(e.message); } };
$('open-create').onclick = () => { $('create-error').textContent=''; $('create-dialog').showModal(); };
document.querySelectorAll('[data-close]').forEach(button => button.onclick = () => $(button.dataset.close).close());
$('create-form').onsubmit = async event => { event.preventDefault(); const button=event.submitter; button.disabled=true; $('create-error').textContent=''; const data=Object.fromEntries(new FormData(event.target)); data.count=Number(data.count); data.max_devices=Number(data.max_devices); try { const result=await api('admin/licenses',{method:'POST',body:JSON.stringify(data)}); codes=result.items.map(x=>x.serial).join('\n'); $('issued-codes').value=codes; $('create-dialog').close(); $('issued-dialog').showModal(); event.target.reset(); page=1; query=''; $('search').value=''; refresh().catch(e=>toast(e.message)); } catch(e) { $('create-error').textContent=e.message; } finally { button.disabled=false; } };
$('issued-dialog').addEventListener('cancel',event=>event.preventDefault());
$('finish-issued').onclick=()=>{codes='';$('issued-codes').value='';$('issued-dialog').close();};
$('copy-codes').onclick=async()=>{try{await navigator.clipboard.writeText(codes);toast('序列码已复制');}catch{$('issued-codes').select();toast('请手动复制选中的序列码');}};
$('download-codes').onclick=()=>{const url=URL.createObjectURL(new Blob([codes+'\n'],{type:'text/plain;charset=utf-8'}));const a=el('a');a.href=url;a.download='考试系统序列码.txt';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
$('search-form').onsubmit=event=>{event.preventDefault();query=$('search').value.trim();page=1;loadLicenses().catch(e=>toast(e.message));};
$('prev').onclick=()=>{page--;loadLicenses().catch(e=>toast(e.message));};$('next').onclick=()=>{page++;loadLicenses().catch(e=>toast(e.message));};
$('events-prev').onclick=()=>{eventPage--;loadEvents().catch(e=>toast(e.message));};$('events-next').onclick=()=>{eventPage++;loadEvents().catch(e=>toast(e.message));};$('refresh-events').onclick=()=>loadEvents().catch(e=>toast(e.message));
document.querySelectorAll('[data-view]').forEach(button=>button.onclick=()=>{const view=button.dataset.view;document.querySelectorAll('[data-view]').forEach(x=>x.classList.toggle('active',x===button));for(const name of ['licenses','events','guide'])$(`${name}-view`).hidden=name!==view;$('stats').hidden=view!=='licenses';$('open-create').hidden=view!=='licenses';$('page-title').textContent={licenses:'序列码管理',events:'操作与激活日志',guide:'使用说明'}[view];$('page-description').textContent={licenses:'管理发放记录与教师机绑定，掌握每一份授权的使用情况。',events:'查看授权变更、登录情况与设备激活结果。',guide:'了解序列码发放、设备管理和离线授权的使用方式。'}[view];if(view==='events')loadEvents().catch(e=>toast(e.message));});
api('admin/session').then(enter).catch(error=>{showLogin();if(error.message!=='请先登录管理后台')$('login-error').textContent=error.message;});
