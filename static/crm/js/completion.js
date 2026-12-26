(() => {
  function initialize() {
    const dialog = document.querySelector('[data-completion-dialog]');
    if (!dialog || dialog.dataset.ready) return;
    dialog.dataset.ready = '1';
    const form = dialog.querySelector('[data-completion-form]');
    const returnFocus = document.activeElement;
    let timer, controller;
    function feedback(text) { const field = dialog.querySelector('[data-completion-feedback]');field.textContent=text;field.hidden=!text; }
    function remove(row) {
      const marker = row.querySelector('[name$="-DELETE"]');
      if (marker) marker.value = 'on';
      row.hidden = true;
      row.querySelectorAll('input,select,textarea').forEach(field => {field.required=false;});
    }
    dialog.querySelectorAll('[data-completion-row]').forEach(row => {
      if (['on','true','1'].includes(row.querySelector('[name$="-DELETE"]')?.value?.toLowerCase())) remove(row);
    });
    function close() {
      if (form.dataset.submitting) return;
      controller?.abort();clearTimeout(timer);dialog.close();dialog.remove();
      if (returnFocus?.isConnected) returnFocus.focus();
    }
    function add(prefix, item = null) {
      const total = form.querySelector(`[name="${prefix}-TOTAL_FORMS"]`);
      if (Number(total.value)>=50) {feedback('Можно добавить не более 50 позиций каждого вида.');return null;}
      if (item && [...dialog.querySelectorAll('[data-completion-rows="stock"] [data-completion-row]')].some(row => !row.hidden && row.querySelector('[name$="-part_item"]').value===item.id)) {feedback('Этот складской экземпляр уже выбран.');return null;}
      const template = dialog.querySelector(`[data-completion-empty="${prefix}"]`);
      const fragment = document.createElement('template');fragment.innerHTML=template.innerHTML.replaceAll('__prefix__',total.value);
      const row = fragment.content.firstElementChild;
      if (item) {row.querySelector('[name$="-part_item"]').value=item.id;row.querySelector('[name$="-display_name"]').value=item.name;row.querySelector('[data-stock-name]').textContent=item.name;}
      dialog.querySelector(`[data-completion-rows="${prefix}"]`).append(row);total.value=String(Number(total.value)+1);
      if (prefix!=='works') form.querySelector('[name=no_parts]').checked=false;
      if (!item) row.querySelector('input:not([type=hidden])')?.focus();
      return row;
    }
    async function search() {
      const input=dialog.querySelector('[data-completion-stock-search]');
      const results=dialog.querySelector('[data-completion-stock-results]');
      controller?.abort();controller=new AbortController();results.textContent='Поиск…';
      try {
        const url=new URL(input.dataset.searchUrl,location.origin);url.searchParams.set('q',input.value);
        const response=await fetch(url,{credentials:'same-origin',signal:controller.signal});
        if(!response.ok) throw new Error('search');
        const page=new DOMParser().parseFromString(await response.text(),'text/html');
        if(!dialog.isConnected) return;
        results.replaceChildren();let count=0;
        page.querySelectorAll('.crm-work').forEach(source=>{
          const id=source.querySelector('[name=part_item]')?.value;if(!id) return;
          const name=source.querySelector('b')?.textContent || 'Деталь';
          const detail=[...source.querySelectorAll('small')].map(e=>e.textContent).join(' · ');
          const cost=source.querySelector('strong')?.textContent || '';
          const row=document.createElement('div');row.className='completion-search-result';
          const label=document.createElement('div');const title=document.createElement('b');title.textContent=name;
          const sub=document.createElement('small');sub.textContent=[detail,cost].filter(Boolean).join(' · ');label.append(title,sub);
          const button=document.createElement('button');button.type='button';button.className='crm-btn';button.textContent='Выбрать';
          button.addEventListener('click',()=>{if(add('stock',{id,name:`${name} · ${detail}`})) feedback('Деталь выбрана. Списание произойдёт только при сохранении.');});
          row.append(label,button);results.append(row);count++;
        });
        if(!count) results.textContent='Доступные детали не найдены.';
      } catch(error) {if(error.name!=='AbortError') results.textContent='Не удалось загрузить склад. Повторите поиск.';}
    }
    dialog.addEventListener('click',event=>{
      const cancel=event.target.closest('[data-completion-close]');if(cancel){event.preventDefault();close();return;}
      const button=event.target.closest('[data-completion-add]');if(button){add(button.dataset.completionAdd);return;}
      const removeButton=event.target.closest('[data-completion-remove]');if(removeButton){remove(removeButton.closest('[data-completion-row]'));return;}
      if(event.target.closest('[data-completion-stock-toggle]')){
        const panel=dialog.querySelector('[data-completion-stock-panel]');panel.hidden=!panel.hidden;
        if(!panel.hidden){panel.querySelector('input').focus();search();}
      }
      if(event.target===dialog) close();
    });
    dialog.querySelector('[data-completion-stock-search]').addEventListener('input',()=>{clearTimeout(timer);timer=setTimeout(search,300);});
    form.addEventListener('submit',event=>{
      if(form.dataset.submitting){event.preventDefault();event.stopImmediatePropagation();return;}
      form.dataset.submitting='1';
      if(!window.htmx) form.querySelector('[data-completion-save]').disabled=true;
    },true);
    ['htmx:sendError','htmx:timeout'].forEach(name => form.addEventListener(name, () => {
      delete form.dataset.submitting;
      feedback('Не удалось получить ответ сервера. Введённые данные сохранены. Повторите отправку: повторный запрос не создаст дубликаты.');
    }));
    dialog.addEventListener('cancel',event=>{event.preventDefault();close();});
    dialog.removeAttribute('open');dialog.showModal();
    dialog.querySelector('[aria-invalid=true],input[name$="-name"]')?.focus();
    if(dialog.querySelector('.completion-error[role=alert]')) dialog.querySelector('.completion-body').scrollTop=0;
  }
  document.addEventListener('htmx:afterRequest',event=>{const form=event.detail.elt?.closest?.('[data-completion-form]');if(form) delete form.dataset.submitting;});
  document.addEventListener('htmx:afterSwap',initialize);
  initialize();
})();
