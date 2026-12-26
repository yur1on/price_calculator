(() => {
  const notice = document.querySelector('[data-issued-warranty]');
  if (!notice || notice.dataset.printInitialized) return;
  notice.dataset.printInitialized = '1';
  const message = notice.querySelector('[data-print-message]');
  const url = new URL(notice.dataset.printUrl, window.location.origin);
  if (url.origin !== window.location.origin) return;
  function openTicket() {
    let ticket = null;
    try { ticket = window.open(url.href, `crm-warranty-${notice.dataset.orderId}`, 'popup,width=980,height=820'); }
    catch (_) { /* A user-initiated document link remains available. */ }
    if (!ticket || ticket.closed) {
      message.textContent = 'Устройство выдано. Браузер заблокировал окно печати — нажмите кнопку справа.';
      return false;
    }
    message.textContent = 'Гарантийный талон открыт для печати. Повторная печать доступна по кнопке.';
    ticket.focus();
    return true;
  }
  notice.querySelector('[data-warranty-reprint]').addEventListener('click', event => {
    if (openTicket()) event.preventDefault();
  });
  openTicket();
})();
