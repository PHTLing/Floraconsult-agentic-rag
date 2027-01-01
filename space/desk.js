const find = sel => element.querySelector(sel);
let busy = false, budget = 0, timer, keyboard = false;
function drawer(on) {
  find('.flora').classList.toggle('open', on);
  find('main').inert = on;
  if (on) find('aside .new').focus();
}
function ready() {
  clearTimeout(timer);
  busy = false;
  const thread = find('.thread');
  if (!thread) return;
  const root = find('.flora');
  root.removeAttribute('aria-busy');
  root.inert = false;
  element.querySelectorAll('aside input')[budget].checked = true;
  for (const img of element.querySelectorAll('img')) {
    const check = () => { if (!img.naturalWidth) img.hidden = true; };
    if (img.complete) check();
    else img.addEventListener('error', check, { once: true });
  }
  thread.scrollTop = thread.scrollHeight;
  if (keyboard && window.innerWidth > 760) find('form input').focus();
}
function send(data) {
  if (busy) return;
  busy = true;
  if (data.action === 'new') budget = 0;
  if (data.action === 'message') data.budget = find('aside input:checked').value;
  drawer(false);
  const root = find('.flora');
  root.setAttribute('aria-busy','true');
  root.inert = true;
  const note = document.createElement('div');
  note.className = 'pending';
  note.textContent = data.action === 'rank' ? 'Đang so sánh các mẫu hoa' : 'Đang trả lời';
  find('.feed').append(note);
  find('.thread').scrollTop = find('.thread').scrollHeight;
  timer = setTimeout(() => {
    note.textContent = 'Phản hồi chậm. Bạn có thể thử lại.';
    note.classList.remove('pending');
    ready();
  }, 60000);
  trigger('submit', data);
}
element.addEventListener('change', e => {
  if (!e.target.matches('aside input')) return;
  budget = Array.from(element.querySelectorAll('aside input')).indexOf(e.target);
  drawer(false);
});
element.addEventListener('keydown', e => {
  if (e.key === 'Escape') drawer(false);
});
element.addEventListener('click', e => {
  const button = e.target.closest('button');
  if (!button || button.closest('form')) return;
  keyboard = false;
  if (button.hasAttribute('data-toggle')) return drawer(!find('.flora').classList.contains('open'));
  if (button.dataset.text) send({action:'message', text:button.dataset.text});
  else send({action:button.dataset.action, id:button.dataset.id || ''});
});
element.addEventListener('submit', e => {
  e.preventDefault();
  const text = find('form input').value.trim();
  keyboard = true;
  if (text) send({action:'message',text});
});
watch('value', () => requestAnimationFrame(ready));
ready();
