// Isolated from analysis: collect only the fields explicitly entered here.
export function basicDiagnostics(userAgent, pathname) {
  const signatures = [['Edge', /Edg(?:e|A|iOS)?\/(\d{1,3})(?:\.|\s|$)/],
    ['Firefox', /(?:Firefox|FxiOS)\/(\d{1,3})(?:\.|\s|$)/],
    ['Chrome', /(?:Chrome|CriOS)\/(\d{1,3})(?:\.|\s|$)/],
    ['Safari', /Version\/(\d{1,3})(?:\.|\s|$).*Safari\//]];
  let browser = 'Other';
  for (const [family, pattern] of signatures) {
    const match = pattern.exec(userAgent);
    if (match) { browser = family + ' ' + match[1]; break; }
  }
  const page = pathname === '/' ? 'analysis' : pathname === '/how-it-works' ? 'methods' :
    ['/third-party-licenses', '/license'].includes(pathname) ? 'licenses' : 'other';
  return {browser, page};
}

export function initIssueReporting(doc = document, win = window) {
  const get = id => doc.getElementById(id);
  const trigger = get('reportIssueOpen'), dialog = get('reportIssueDialog'), form = get('reportIssueForm');
  if (!trigger || !dialog || !form) return;
  const description = get('reportDescription'), email = get('reportEmail'), details = get('reportDiagnostics');
  const send = get('reportIssueSend'), status = get('reportIssueStatus'), reference = get('reportIssueReference');
  const verificationRetry = get('reportVerificationRetry'), widgetBox = get('reportTurnstile');
  let config = null, id = win.crypto.randomUUID(), token = '', widget = null;
  let loading = false, busy = false, pending = null, uncertain = false, sent = false, scriptPromise;
  let verificationGeneration = 0;
  let closeHandled = false;
  const setStatus = message => { status.textContent = message; };
  const diagnostics = () => basicDiagnostics(win.navigator.userAgent, win.location.pathname);
  const update = () => {
    send.disabled = !config?.enabled || !token || busy || sent || !form.checkValidity() || description.value.trim().length < 10;
    send.textContent = busy ? 'Sending…' : uncertain ? 'Retry same report' : 'Send report';
    description.readOnly = email.readOnly = busy || uncertain;
    details.disabled = busy || uncertain;
    const info = diagnostics();
    get('reportDiagnosticsPreview').textContent = details.checked ?
      `${info.browser} · ${info.page} · app ${config?.app_version || 'unknown'}` :
      'Browser family and version, page category, and app version only.';
  };
  async function jsonRequest(path, init, timeout) {
    const abort = new AbortController(), timer = win.setTimeout(() => abort.abort(), timeout);
    try {
      const response = await win.fetch(path, {...init, credentials: 'same-origin', cache: 'no-store',
        redirect: 'error', signal: abort.signal});
      return {response, data: await response.json()};
    } finally { win.clearTimeout(timer); }
  }
  function loadTurnstile() {
    if (win.turnstile) return Promise.resolve();
    if (scriptPromise) return scriptPromise;
    scriptPromise = new Promise((resolve, reject) => {
      const script = doc.createElement('script');
      const timer = win.setTimeout(() => { script.remove(); reject(new Error('Verification unavailable')); }, 15000);
      script.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
      script.async = true;
      script.referrerPolicy = 'no-referrer';
      script.onload = () => { win.clearTimeout(timer); win.turnstile ? resolve() : reject(new Error('Verification unavailable')); };
      script.onerror = () => { win.clearTimeout(timer); script.remove(); reject(new Error('Verification unavailable')); };
      doc.head.append(script);
    }).catch(error => { scriptPromise = null; throw error; });
    return scriptPromise;
  }
  async function renderVerification() {
    if (!config?.enabled || !dialog.open || busy || sent) return;
    const generation = ++verificationGeneration;
    token = ''; update(); verificationRetry.hidden = true;
    try {
      await loadTurnstile();
      if (generation !== verificationGeneration || !dialog.open || busy || sent) return;
      if (widget !== null) win.turnstile.remove(widget);
      widget = win.turnstile.render(widgetBox, {
        sitekey: config.site_key, action: 'report_issue', cData: id, theme: 'light',
        size: widgetBox.clientWidth < 300 ? 'compact' : 'flexible',
        callback: value => { if (generation === verificationGeneration) { token = value; update(); } },
        'expired-callback': () => { if (generation === verificationGeneration) { token = ''; update(); verificationRetry.hidden = false; } },
        'error-callback': () => {
          if (generation !== verificationGeneration) return;
          token = ''; update(); verificationRetry.hidden = false;
          setStatus('The anti-spam check could not load. Your draft is still here. Retry verification.');
        },
      });
    } catch {
      if (generation !== verificationGeneration) return;
      token = ''; update(); verificationRetry.hidden = false;
      setStatus('The anti-spam check could not load. Your draft is still here. Retry verification.');
    }
  }
  async function configure() {
    if (loading) return;
    loading = true;
    setStatus('Checking availability…');
    try {
      const {response, data} = await jsonRequest('/api/issue-reports/config', {}, 15000);
      if (!response.ok || typeof data?.enabled !== 'boolean') throw new Error('Unavailable');
      config = data;
      setStatus(data.enabled ? '' : 'Issue reporting is not enabled on this installation yet. Your draft stays in this tab.');
      await renderVerification();
    } catch { setStatus('Issue reporting is temporarily unavailable. Close and reopen this form to try again. Your draft stays in this tab.'); }
    finally { loading = false; update(); }
  }
  trigger.addEventListener('click', () => {
    if (sent) {
      sent = false; id = win.crypto.randomUUID(); reference.hidden = true;
      token = ''; setStatus('');
    }
    closeHandled = false;
    dialog.showModal();
    description.focus();
    if (!config?.enabled) void configure();
    else { update(); void renderVerification(); }
  });
  const afterClose = () => {
    // A native close event may arrive after the dialog has been reopened.
    if (dialog.open || closeHandled) return;
    closeHandled = true;
    // Keep an unconfirmed draft in memory, including its original identifier.
    verificationGeneration++;
    token = '';
    if (widget !== null) { win.turnstile?.remove(widget); widget = null; }
    trigger.focus();
  };
  get('reportIssueClose').addEventListener('click', () => { dialog.close(); afterClose(); });
  dialog.addEventListener('close', afterClose);
  form.addEventListener('input', update);
  verificationRetry.addEventListener('click', () => { if (!busy) void renderVerification(); });
  form.addEventListener('submit', async event => {
    event.preventDefault(); update();
    if (send.disabled) return;
    pending = pending || {id, description: description.value.trim(), email: email.value.trim(),
      diagnostics: details.checked ? diagnostics() : null};
    busy = true; update();
    reference.textContent = 'Report reference: ' + id;
    reference.hidden = false;
    setStatus('Sending privately… Please keep this tab open.');
    try {
      const {response, data} = await jsonRequest('/api/issue-reports', {method: 'POST',
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({...pending, turnstile_token: token})}, 60000);
      if (response.ok && data?.ok === true && data.report_id === id) {
        sent = true; uncertain = false; pending = null; form.reset();
        setStatus('Report received. Thank you. The maintainer can reply if you included an email address.');
        if (widget !== null) { win.turnstile.remove(widget); widget = null; }
      } else {
        uncertain = uncertain || data?.retry_same_report !== false;
        setStatus(typeof data?.error === 'string' ? data.error : 'Delivery was not confirmed. Retry this same report.');
        if (!uncertain) { pending = null; id = win.crypto.randomUUID(); reference.hidden = true; }
      }
    } catch {
      uncertain = true;
      setStatus('Delivery was not confirmed. Your draft is kept here. Complete verification and retry the same report to avoid duplicates.');
    } finally {
      busy = false; token = ''; update();
      if (!sent) await renderVerification();
    }
  });
  update();
}

if (typeof document !== 'undefined') initIssueReporting();
