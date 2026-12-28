/* script.js — Core site utilities */

/* ── Theme: set before CSS loads to prevent FOUC ─────────────── */
/* (This logic also runs inline in <head> via a tiny inline script) */

function _scriptInit() {

  /* ── Dark / Light mode toggle ────────────────────────────── */
  const themeBtn = document.getElementById('themeToggleBtn');

  function applyTheme(theme) {
    document.documentElement.setAttribute('data-bs-theme', theme);
    localStorage.setItem('bsTheme', theme);
    if (themeBtn) {
      themeBtn.querySelector('.theme-icon').textContent = theme === 'dark' ? '☀️' : '🌙';
      themeBtn.setAttribute('aria-label', theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode');
    }
  }

  if (themeBtn) {
    themeBtn.addEventListener('click', () => {
      const current = document.documentElement.getAttribute('data-bs-theme') || 'dark';
      applyTheme(current === 'dark' ? 'light' : 'dark');
    });
    // Sync icon on load
    const saved = localStorage.getItem('bsTheme') || 'dark';
    const icon = themeBtn.querySelector('.theme-icon');
    if (icon) icon.textContent = saved === 'dark' ? '☀️' : '🌙';
  }

  /* ── Dynamic copyright year ──────────────────────────────── */
  document.querySelectorAll('[data-year]').forEach(el => {
    el.textContent = new Date().getFullYear();
  });

  /* ── Scroll progress bar ────────────────────────────────── */
  const progressBar = document.createElement('div');
  progressBar.id = 'scroll-progress';
  document.body.prepend(progressBar);
  function updateProgress() {
    const scrollTop  = window.scrollY;
    const docHeight  = document.documentElement.scrollHeight - window.innerHeight;
    const pct        = docHeight > 0 ? (scrollTop / docHeight) * 100 : 0;
    progressBar.style.width = pct + '%';
  }
  window.addEventListener('scroll', updateProgress, { passive: true });
  updateProgress();

  /* ── Navbar shrink on scroll ─────────────────────────────── */
  const mainNav = document.getElementById('mainNav');
  if (mainNav) {
    window.addEventListener('scroll', () => {
      mainNav.classList.toggle('nav-scrolled', window.scrollY > 40);
    }, { passive: true });
  }

  /* ── Scroll reveal (all variants) ───────────────────────── */
  const revealSels = '.reveal, .reveal-left, .reveal-right, .reveal-scale';
  const reveals = document.querySelectorAll(revealSels);
  if (reveals.length) {
    const obs = new IntersectionObserver(
      entries => entries.forEach(e => {
        if (e.isIntersecting) { e.target.classList.add('visible'); obs.unobserve(e.target); }
      }),
      { threshold: 0.08 }
    );
    reveals.forEach(el => obs.observe(el));
  }

  /* ── Auto-stagger cards in rows ──────────────────────────── */
  document.querySelectorAll('.row').forEach(row => {
    const cards = row.querySelectorAll(':scope > .col > .card, :scope > [class*="col"] > .card');
    if (cards.length < 2) return;
    cards.forEach((card, i) => {
      if (!card.classList.contains('reveal') && !card.classList.contains('reveal-scale')) {
        card.classList.add('reveal-scale');
      }
      const delay = Math.min(i + 1, 6);
      card.classList.add('reveal-d' + delay);
    });
  });
  // Re-observe newly classed cards
  document.querySelectorAll('.reveal-scale:not([data-obs])').forEach(el => {
    el.dataset.obs = '1';
    const obs2 = new IntersectionObserver(entries => entries.forEach(e => {
      if (e.isIntersecting) { e.target.classList.add('visible'); obs2.unobserve(e.target); }
    }), { threshold: 0.06 });
    obs2.observe(el);
  });

  /* ── Ripple effect on all buttons ────────────────────────── */
  document.addEventListener('click', e => {
    const btn = e.target.closest('.btn');
    if (!btn) return;
    const r    = document.createElement('span');
    const rect = btn.getBoundingClientRect();
    const size = Math.max(rect.width, rect.height);
    r.className = 'ripple';
    r.style.cssText = `width:${size}px;height:${size}px;left:${e.clientX - rect.left - size/2}px;top:${e.clientY - rect.top - size/2}px`;
    btn.appendChild(r);
    r.addEventListener('animationend', () => r.remove());
  });

  /* ── data-action delegation (inbox/projects) ─────────────── */
  document.addEventListener('click', e => {
    const btn = e.target.closest('[data-action]');
    if (!btn) return;
    const action = btn.dataset.action;
    if (action === 'mark-read')         { const idx = parseInt(btn.dataset.idx, 10); if (typeof markRead         === 'function') markRead(idx); }
    else if (action === 'delete-submission') { const idx = parseInt(btn.dataset.idx, 10); if (typeof deleteSubmission === 'function') deleteSubmission(idx); }
    else if (action === 'delete-project')   { const id  = parseInt(btn.dataset.id,  10); if (typeof deleteDynamicProject === 'function') deleteDynamicProject(id); }
  });

  /* ── Ambient hero orbs ───────────────────────────────────── */
  document.querySelectorAll('.hero-section').forEach(hero => {
    const orbs = [
      { size: 320, color: 'rgba(255,88,17,0.45)',  dur: 10, delay: 0   },
      { size: 220, color: 'rgba(0,229,255,0.20)',  dur: 13, delay: 3.5 },
      { size: 180, color: 'rgba(255,88,17,0.28)',  dur: 7,  delay: 1.5 },
      { size: 140, color: 'rgba(0,229,255,0.14)',  dur: 9,  delay: 5   },
    ];
    orbs.forEach(o => {
      const div = document.createElement('div');
      div.className = 'hero-orb';
      div.style.cssText = [
        `width:${o.size}px`, `height:${o.size}px`,
        `background:${o.color}`,
        `left:${10 + Math.random() * 75}%`,
        `bottom:${-20 + Math.random() * 60}%`,
        `animation-duration:${o.dur}s`,
        `animation-delay:${o.delay}s`,
      ].join(';');
      hero.appendChild(div);
    });
  });

  /* ── Number count-up for [data-count] elements ───────────── */
  const counters = document.querySelectorAll('[data-count]');
  if (counters.length) {
    const countObs = new IntersectionObserver(entries => {
      entries.forEach(e => {
        if (!e.isIntersecting) return;
        const el     = e.target;
        const target = parseFloat(el.dataset.count);
        const prefix = el.dataset.prefix || '';
        const suffix = el.dataset.suffix || '';
        const dec    = el.dataset.decimals ? parseInt(el.dataset.decimals) : 0;
        const dur    = 1400;
        const start  = performance.now();
        const tick   = now => {
          const progress = Math.min((now - start) / dur, 1);
          const eased    = 1 - Math.pow(1 - progress, 3);
          el.textContent = prefix + (target * eased).toFixed(dec) + suffix;
          if (progress < 1) requestAnimationFrame(tick);
        };
        requestAnimationFrame(tick);
        countObs.unobserve(el);
      });
    }, { threshold: 0.5 });
    counters.forEach(el => countObs.observe(el));
  }

  /* ── Contact form → localStorage submissions (for admin view) */
  const contactForm = document.getElementById('contactForm');
  if (contactForm) {
    contactForm.addEventListener('submit', e => {
      e.preventDefault();
      const name    = document.getElementById('cf-name')?.value.trim()   || '';
      const email   = document.getElementById('cf-email')?.value.trim()  || '';
      const subject = document.getElementById('cf-subject')?.value.trim() || '';
      const message = document.getElementById('cf-message')?.value.trim() || '';
      if (!name || !email || !message) return;

      // Honeypot check — bots fill the hidden "website" field, humans never see it
      const botField = document.getElementById('cf-website')?.value || '';
      if (botField) {
        if (window.SiteAnalytics) window.SiteAnalytics.track('bot_form', { field: 'website', email });
        // Show success to fool the bot, but discard the submission
        contactForm.innerHTML = `<div class="text-center py-4"><div class="fs-1 mb-3">✅</div><h3 class="h5 mb-2">Message received!</h3><p class="text-secondary mb-0">Thanks for reaching out — I'll get back to you soon.</p></div>`;
        return;
      }
      const submissions = lsGet('contact_submissions');
      submissions.unshift({
        id: Date.now(),
        name, email, subject, message,
        date: new Date().toLocaleString(),
        read: false,
      });
      localStorage.setItem('contact_submissions', JSON.stringify(submissions));
      // Show success state
      contactForm.innerHTML = `
        <div class="text-center py-4">
          <div class="fs-1 mb-3">✅</div>
          <h3 class="h5 mb-2">Message received!</h3>
          <p class="text-secondary mb-0">Thanks for reaching out — I'll get back to you soon.</p>
        </div>`;
    });
  }

  /* ── Admin: render contact submissions ────────────────────── */
  const inboxEl = document.getElementById('admin-inbox');
  if (inboxEl && typeof RBAC !== 'undefined' && RBAC.isAtLeast('admin')) {
    renderInbox(inboxEl);
  }

  /* ── Admin: dynamic projects ─────────────────────────────── */
  if (typeof RBAC !== 'undefined' && RBAC.isAtLeast('editor')) {
    initDynamicProjects();
  }

  /* ── Navbar hamburger fallback (if Bootstrap JS blocked/slow) ── */
  if (typeof bootstrap === 'undefined') {
    const toggler  = document.querySelector('.navbar-toggler');
    const collapse = document.getElementById('navContent');
    if (toggler && collapse) {
      toggler.addEventListener('click', function () {
        const open = collapse.classList.toggle('show');
        toggler.setAttribute('aria-expanded', open ? 'true' : 'false');
      });
      // Close menu when a nav link is clicked on mobile
      collapse.querySelectorAll('.nav-link').forEach(function (link) {
        link.addEventListener('click', function () {
          collapse.classList.remove('show');
          toggler.setAttribute('aria-expanded', 'false');
        });
      });
    }

    // Login modal fallback is handled by roles.js
  }
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', _scriptInit);
} else {
  _scriptInit();
}

/* ── Inbox renderer ──────────────────────────────────────────── */
function renderInbox(container) {
  const submissions = lsGet('contact_submissions');
  if (!submissions.length) {
    container.innerHTML = '<p class="text-secondary">No submissions yet.</p>';
    return;
  }
  container.innerHTML = submissions.map((s, i) => `
    <div class="card mb-2 ${s.read ? '' : 'border-primary'}">
      <div class="card-body py-2">
        <div class="d-flex justify-content-between">
          <strong>${escHtml(s.name)}</strong>
          <small class="text-secondary">${escHtml(s.date)}</small>
        </div>
        <div class="text-secondary small">${escHtml(s.email)}</div>
        ${s.subject ? `<div class="small fw-semibold mt-1">${escHtml(s.subject)}</div>` : ''}
        <p class="mb-1 mt-1 small">${escHtml(s.message)}</p>
        <button class="btn btn-sm btn-outline-secondary" data-action="mark-read" data-idx="${i}">
          ${s.read ? 'Mark Unread' : 'Mark Read'}
        </button>
        <button class="btn btn-sm btn-outline-danger ms-1" data-action="delete-submission" data-idx="${i}">Delete</button>
      </div>
    </div>
  `).join('');
}

function markRead(idx) {
  const subs = lsGet('contact_submissions');
  if (subs[idx]) { subs[idx].read = !subs[idx].read; localStorage.setItem('contact_submissions', JSON.stringify(subs)); }
  const inboxEl = document.getElementById('admin-inbox');
  if (inboxEl) renderInbox(inboxEl);
}

function deleteSubmission(idx) {
  const subs = lsGet('contact_submissions');
  subs.splice(idx, 1);
  localStorage.setItem('contact_submissions', JSON.stringify(subs));
  const inboxEl = document.getElementById('admin-inbox');
  if (inboxEl) renderInbox(inboxEl);
}

/* ── Dynamic projects (editor/admin add project) ─────────────── */
function initDynamicProjects() {
  const grid = document.getElementById('projects-grid');
  const addForm = document.getElementById('add-project-form');
  if (!grid || !addForm) return;

  // Render saved projects
  renderDynamicProjects(grid);

  addForm.addEventListener('submit', e => {
    e.preventDefault();
    const title = document.getElementById('proj-title').value.trim();
    const desc  = document.getElementById('proj-desc').value.trim();
    const url   = document.getElementById('proj-url').value.trim();
    const link  = document.getElementById('proj-link').value.trim();
    if (!title) return;

    const projects = lsGet('dynamic_projects');
    projects.push({ id: Date.now(), title, desc, url, link });
    localStorage.setItem('dynamic_projects', JSON.stringify(projects));
    renderDynamicProjects(grid);
    addForm.reset();
    bootstrap.Modal.getInstance(document.getElementById('addProjectModal'))?.hide();
  });
}

function projectSortKey(title) {
  return String(title || '').toLowerCase().replace(/[^a-z0-9.]+/g, ' ').trim();
}

function renderDynamicProjects(grid) {
  // Remove existing dynamic cards
  grid.querySelectorAll('[data-dynamic-project]').forEach(el => el.remove());

  const projects = lsGet('dynamic_projects');
  const isAdmin  = typeof RBAC !== 'undefined' && RBAC.isAtLeast('admin');

  projects.forEach(p => {
    const col = document.createElement('div');
    col.className = 'col';
    col.setAttribute('data-dynamic-project', p.id);
    col.innerHTML = `
      <div class="card h-100">
        <div class="card-body">
          <h3 class="card-title h5">${escHtml(p.title)}</h3>
          <p class="card-text">${escHtml(p.desc)}</p>
        </div>
        <div class="card-footer d-flex gap-2 flex-wrap">
          ${p.link ? `<a href="${escHtml(p.link)}" class="btn btn-sm btn-primary">View Project</a>` : ''}
          ${isAdmin ? `<button class="btn btn-sm btn-outline-danger" data-action="delete-project" data-id="${p.id}">Delete</button>` : ''}
        </div>
      </div>`;
    // The grid is alphabetical; slot the card in by title.
    const key = projectSortKey(p.title);
    const next = [...grid.children].find(c => projectSortKey(c.querySelector('.card-title')?.textContent) > key);
    grid.insertBefore(col, next || null);
  });
}

function deleteDynamicProject(id) {
  let projects = lsGet('dynamic_projects');
  projects = projects.filter(p => p.id !== id);
  localStorage.setItem('dynamic_projects', JSON.stringify(projects));
  const grid = document.getElementById('projects-grid');
  if (grid) renderDynamicProjects(grid);
}

/* ── Safe localStorage parse helper ─────────────────────────── */
function lsGet(key) {
  try { return JSON.parse(localStorage.getItem(key) || '[]'); } catch(e) { return []; }
}

/* ── HTML escape helper ──────────────────────────────────────── */
function escHtml(str) {
  return String(str).replace(/[&<>"']/g, c =>
    ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[c])
  );
}

/* ================================================================
   MATRIX RAIN + TYPEWRITER + CYBER TERMINAL
   ================================================================ */

/* ── Matrix rain canvas ──────────────────────────────────────── */
function initMatrixRain() {
  var canvas = document.getElementById('matrix-canvas');
  if (!canvas) return;
  var ctx = canvas.getContext('2d');

  var CHARS = '01アイウエオカキクケコサシスセソABCDEFGHIJKLMNOPQRSTUVWXYZ@#$%&><';
  var SIZE  = 13;
  var cols, drops;

  function resize() {
    canvas.width  = canvas.offsetWidth;
    canvas.height = canvas.offsetHeight;
    cols  = Math.floor(canvas.width / SIZE) || 1;
    drops = Array.from({ length: cols }, function() { return Math.random() * -40; });
  }
  resize();
  window.addEventListener('resize', resize);

  var raf, last = 0;
  function draw(ts) {
    if (ts - last < 55) { raf = requestAnimationFrame(draw); return; }
    last = ts;

    ctx.fillStyle = 'rgba(5,13,26,0.12)';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.font = SIZE + 'px JetBrains Mono, Courier New';

    for (var i = 0; i < cols; i++) {
      var ch = CHARS[Math.floor(Math.random() * CHARS.length)];
      var y  = drops[i] * SIZE;
      var r  = Math.random();
      ctx.fillStyle = r > 0.98 ? '#ffffff'
                    : r > 0.93 ? '#00e5ff'
                    : r > 0.82 ? '#7ec8e3'
                    : r > 0.72 ? '#ff7a40'
                    :             'rgba(255,88,17,0.28)';
      ctx.fillText(ch, i * SIZE, y);
      if (y > canvas.height && Math.random() > 0.975) drops[i] = Math.random() * -20;
      drops[i] += 1;
    }
    raf = requestAnimationFrame(draw);
  }

  var obs = new IntersectionObserver(function(entries) {
    entries.forEach(function(e) {
      if (e.isIntersecting) { raf = requestAnimationFrame(draw); }
      else { cancelAnimationFrame(raf); }
    });
  });
  obs.observe(canvas);
}

/* ── Hero subtitle typewriter ────────────────────────────────── */
function initHeroTypewriter() {
  var el = document.querySelector('.hero-subtitle');
  if (!el) return;
  var text = 'Cybersecurity Professional\u00a0·\u00a0Full-Stack Developer\u00a0·\u00a0U.S. Army Veteran';
  var i = 0;
  el.innerHTML = '<span class="cur">▋</span>';

  function type() {
    if (i < text.length) {
      el.innerHTML = text.slice(0, i + 1) + '<span class="cur">▋</span>';
      i++;
      setTimeout(type, i < 5 ? 120 : 38);
    } else {
      el.innerHTML = text + '<span class="cur">▋</span>';
      setTimeout(function() {
        var cur = el.querySelector('.cur');
        if (cur) cur.style.display = 'none';
      }, 3200);
    }
  }
  setTimeout(type, 900);
}

/* ── Cyber Terminal ──────────────────────────────────────────── */
function initTerminal() {
  var body  = document.getElementById('terminal-body');
  var input = document.getElementById('terminal-input');
  if (!body || !input) return;

  var PROMPT = '<span class="t-prompt">jrojas@secure:~$</span>&nbsp;';
  var cmdHistory = [], histIdx = -1;
  var typing = false;

  var RESPONSES = {
    help: [
      '<span class="t-accent">Available commands</span>',
      '',
      '  <span class="t-cmd">whoami</span>     ·  About Jessica Rojas',
      '  <span class="t-cmd">skills</span>     ·  Technical skill matrix',
      '  <span class="t-cmd">certs</span>      ·  Certifications & credentials',
      '  <span class="t-cmd">exp</span>        ·  Work experience',
      '  <span class="t-cmd">status</span>     ·  Live system status check',
      '  <span class="t-cmd">scan</span>       ·  Run vulnerability scan',
      '  <span class="t-cmd">isms</span>       ·  ISO 27001 document library',
      '  <span class="t-cmd">contact</span>    ·  Get in touch',
      '  <span class="t-cmd">clear</span>      ·  Clear terminal',
      '',
      '  <span class="t-dim">↑ ↓  command history  ·  Ctrl+L  clear</span>',
    ],
    whoami: [
      '<span class="t-accent">[ IDENTITY RECORD ]</span>',
      '',
      '  Name        <span class="t-val">Jessica Rojas</span>',
      '  Title       <span class="t-val">Cybersecurity Professional · Enterprise Systems Manager</span>',
      '  Service     <span class="t-val">U.S. Army National Guard — Utah</span>',
      '  Education   <span class="t-val">MS · Cybersecurity & Information Assurance</span>',
      '  Focus       <span class="t-val">CMMC · ISO 27001 · AI Governance · GRC</span>',
      '  Status      <span class="t-green">● ONLINE</span>',
    ],
    skills: [
      '<span class="t-accent">[ SKILL MATRIX ]</span>',
      '',
      '  Frameworks  <span class="t-val">CMMC · NIST SP 800-171 · ISO/IEC 27001:2022 · SOC 2</span>',
      '  Security    <span class="t-val">Pen Testing · SIEM · IAM · Risk Assessment · BCP/DR</span>',
      '  Languages   <span class="t-val">Python · JavaScript · SQL · Bash · PowerShell</span>',
      '  Platforms   <span class="t-val">AWS · Azure · Linux · Windows Server · Docker</span>',
      '  Dev         <span class="t-val">React · Node.js · REST APIs · Git · CI/CD</span>',
      '  Governance  <span class="t-val">AI Governance · GRC · Audit Management · Policy Writing</span>',
    ],
    certs: [
      '<span class="t-accent">[ CERTIFICATIONS ]</span>',
      '',
      '  <span class="t-green">✔</span>  <span class="t-val">CISSP</span>   Certified Information Systems Security Professional',
      '  <span class="t-green">✔</span>  <span class="t-val">CEH</span>     Certified Ethical Hacker',
      '  <span class="t-green">✔</span>  <span class="t-val">ECES</span>    EC-Council Certified Encryption Specialist',
      '  <span class="t-green">✔</span>  <span class="t-val">Sec+</span>    CompTIA Security+',
      '  <span class="t-green">✔</span>  <span class="t-val">CMMC L2</span> Certified Practitioner',
    ],
    exp: [
      '<span class="t-accent">[ EXPERIENCE LOG ]</span>',
      '',
      '  2022 — Present  <span class="t-val">Enterprise Systems Manager</span>',
      '  2021 — 2022     <span class="t-val">Fullstack Developer · GMRE, Inc.</span>',
      '  2020 — 2021     <span class="t-val">Associate Fullstack Programmer · Weber State University</span>',
      '  2016 — 2020     <span class="t-val">U.S. Army National Guard · Utah</span>',
    ],
    isms: [
      '<span class="t-accent">[ ISO 27001:2022 ISMS LIBRARY ]</span>',
      '',
      '  Documents    <span class="t-val">43 files</span>  (18 Policies · 12 Procedures · 12 Templates)',
      '  Standard     <span class="t-val">ISO/IEC 27001:2022 — full Annex A coverage</span>',
      '  Themes       <span class="t-val">Organizational · People · Physical · Technological</span>',
      '  Status       <span class="t-green">● AUDIT READY</span>',
      '',
      '  <span class="t-dim">→</span>  <a href="isms/index.html" class="t-link">Open ISMS Library ↗</a>',
    ],
    contact: [
      '<span class="t-accent">[ CONTACT CHANNELS ]</span>',
      '',
      '  GitHub    <a href="https://github.com/jessicarojas1" target="_blank" class="t-link">github.com/jessicarojas1</a>',
      '  LinkedIn  <a href="https://www.linkedin.com/in/jessica-rojas-33212918a" target="_blank" class="t-link">linkedin.com/in/jessica-rojas</a>',
      '  Form      <a href="contact.html" class="t-link">jessicarojas1.github.io/contact</a>',
    ],
  };

  function appendLine(html) {
    var el = document.createElement('div');
    el.className = 'terminal-line';
    el.innerHTML = html;
    body.appendChild(el);
    body.scrollTop = body.scrollHeight;
  }

  function typeLines(lines, idx, done) {
    if (idx >= lines.length) { typing = false; if (done) done(); return; }
    typing = true;
    appendLine(lines[idx]);
    setTimeout(function() { typeLines(lines, idx + 1, done); }, 38);
  }

  function runStatus() {
    typing = true;
    var checks = [
      'Firewall rules', 'IDS/IPS sensors', 'AES-256 encryption',
      'Access controls', 'TLS certificate', 'Patch baseline',
      'MFA enforcement', 'Backup integrity', 'Audit logging'
    ];
    appendLine('<span class="t-accent">[ RUNNING SYSTEM STATUS CHECK ]</span>');
    appendLine('');
    var i = 0;
    function next() {
      if (i >= checks.length) {
        setTimeout(function() {
          appendLine('');
          appendLine('<span class="t-green">✔ All systems nominal. Threat level: <strong>LOW</strong></span>');
          typing = false;
        }, 300);
        return;
      }
      var label = checks[i++];
      var line = document.createElement('div');
      line.className = 'terminal-line';
      line.innerHTML = '  <span class="t-dim">►</span> Checking ' + label + '...';
      body.appendChild(line);
      body.scrollTop = body.scrollHeight;
      setTimeout(function() {
        line.innerHTML = '  <span class="t-green">✔</span>  ' + label + ' <span class="t-dim">· · ·</span> <span class="t-green">OK</span>';
        next();
      }, 160);
    }
    next();
  }

  function runScan() {
    typing = true;
    var targets = ['auth_module', 'session_manager', 'api_gateway', 'isms_docs', 'crypto_layer', 'rbac_engine'];
    appendLine('<span class="t-accent">[ INITIATING VULNERABILITY SCAN ]</span>');
    appendLine('  <span class="t-dim">Scope: localhost · Protocol: internal</span>');
    appendLine('');
    var i = 0;
    function next() {
      if (i >= targets.length) {
        setTimeout(function() {
          appendLine('');
          appendLine('  CVEs found     <span class="t-green">0</span>');
          appendLine('  Misconfigs     <span class="t-green">0</span>');
          appendLine('  Open ports     <span class="t-green">443/tls only</span>');
          appendLine('');
          appendLine('<span class="t-green">✔ Scan complete. Environment is secure.</span>');
          typing = false;
        }, 350);
        return;
      }
      var t = targets[i++];
      var line = document.createElement('div');
      line.className = 'terminal-line';
      line.innerHTML = '  <span class="t-dim">⬡</span> scanning ' + t + '...';
      body.appendChild(line);
      body.scrollTop = body.scrollHeight;
      setTimeout(function() {
        line.innerHTML = '  <span class="t-green">✔</span> ' + t + ' <span class="t-dim">— 0 findings</span>';
        next();
      }, 200);
    }
    next();
  }

  function handleCommand(cmd) {
    cmd = cmd.trim().substring(0, 100);
    if (!cmd) return;
    cmdHistory.unshift(cmd);
    if (cmdHistory.length > 50) cmdHistory.length = 50;
    histIdx = -1;

    appendLine('');
    appendLine(PROMPT + escHtml(cmd));
    appendLine('');

    var key = cmd.toLowerCase();
    if (key === 'clear' || key === 'cls') { body.innerHTML = ''; return; }
    if (key === 'status') { runStatus(); return; }
    if (key === 'scan')   { runScan();   return; }

    if (Object.prototype.hasOwnProperty.call(RESPONSES, key)) {
      typeLines(RESPONSES[key], 0, null);
    } else {
      appendLine('<span class="t-err">command not found: ' + escHtml(cmd) + '</span>  <span class="t-dim">(try <span class="t-cmd">help</span>)</span>');
    }
    appendLine('');
  }

  /* Intro sequence */
  var intro = [
    '<span class="t-accent">╔══════════════════════════════════════════════╗</span>',
    '<span class="t-accent">║  SECURE SHELL · jessicarojas1.github.io      ║</span>',
    '<span class="t-accent">╚══════════════════════════════════════════════╝</span>',
    '',
    '  <span class="t-dim">Protocol: HTTPS/TLS 1.3 · Session encrypted · Auth: OK</span>',
    '',
    '  Welcome. Type <span class="t-cmd">help</span> to explore.',
    '',
  ];
  typeLines(intro, 0, null);

  input.addEventListener('keydown', function(e) {
    if (e.key === 'Enter') {
      if (typing) return;
      var cmd = input.value;
      input.value = '';
      handleCommand(cmd);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (histIdx < cmdHistory.length - 1) { histIdx++; input.value = cmdHistory[histIdx]; }
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (histIdx > 0) { histIdx--; input.value = cmdHistory[histIdx]; }
      else { histIdx = -1; input.value = ''; }
    } else if (e.key === 'l' && e.ctrlKey) {
      e.preventDefault(); body.innerHTML = '';
    } else if (e.key === 'Tab') {
      e.preventDefault();
      var v = input.value.trim().toLowerCase();
      if (!v) return;
      var all = Object.keys(RESPONSES).concat(['status','scan','clear']);
      var match = all.filter(function(c) { return c.startsWith(v); });
      if (match.length === 1) input.value = match[0];
    }
  });

  /* Click anywhere in terminal body to focus input */
  body.addEventListener('click', function() { input.focus(); });
}

/* ── Skill fill bars ─────────────────────────────────────────── */
function initSkillBars() {
  var bars = document.querySelectorAll('.skill-bar-fill[data-fill]');
  if (!bars.length) return;
  var obs = new IntersectionObserver(function(entries) {
    entries.forEach(function(e) {
      if (!e.isIntersecting) return;
      var bar = e.target;
      bar.style.width = (parseFloat(bar.dataset.fill) || 0) + '%';
      bar.classList.add('filled');
      obs.unobserve(bar);
    });
  }, { threshold: 0.25 });
  bars.forEach(function(b) { obs.observe(b); });
}

/* ── Particle network canvas (skills section background) ─────── */
function initNodeCanvas() {
  var canvas = document.getElementById('node-canvas');
  if (!canvas) return;
  var ctx    = canvas.getContext('2d');
  var NODES  = 60, CONNECT = 130;
  var nodes  = [], raf, running = false;

  function resize() {
    var wrap = canvas.parentElement;
    canvas.width  = wrap.offsetWidth  || 800;
    canvas.height = wrap.offsetHeight || 420;
  }
  function spawn() {
    nodes = [];
    for (var i = 0; i < NODES; i++) {
      nodes.push({
        x:  Math.random() * canvas.width,
        y:  Math.random() * canvas.height,
        vx: (Math.random() - 0.5) * 0.45,
        vy: (Math.random() - 0.5) * 0.45,
        r:  1.2 + Math.random() * 1.6
      });
    }
  }
  function draw() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    nodes.forEach(function(n) {
      n.x += n.vx; n.y += n.vy;
      if (n.x < 0 || n.x > canvas.width)  n.vx *= -1;
      if (n.y < 0 || n.y > canvas.height) n.vy *= -1;
    });
    for (var i = 0; i < nodes.length; i++) {
      for (var j = i + 1; j < nodes.length; j++) {
        var dx = nodes[i].x - nodes[j].x, dy = nodes[i].y - nodes[j].y;
        var d  = Math.sqrt(dx * dx + dy * dy);
        if (d < CONNECT) {
          var alpha = (1 - d / CONNECT) * 0.5;
          ctx.beginPath();
          var useCyan = (i + j) % 3 === 0;
          ctx.strokeStyle = useCyan
            ? 'rgba(0,229,255,' + alpha + ')'
            : 'rgba(255,88,17,' + alpha + ')';
          ctx.lineWidth   = 0.8;
          ctx.moveTo(nodes[i].x, nodes[i].y);
          ctx.lineTo(nodes[j].x, nodes[j].y);
          ctx.stroke();
        }
      }
    }
    nodes.forEach(function(n, idx) {
      ctx.beginPath();
      ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2);
      ctx.fillStyle = idx % 4 === 0 ? 'rgba(0,229,255,0.75)' : 'rgba(255,88,17,0.65)';
      ctx.fill();
    });
    if (running) raf = requestAnimationFrame(draw);
  }
  function start() { if (!running) { running = true; raf = requestAnimationFrame(draw); } }
  function stop()  { running = false; cancelAnimationFrame(raf); }

  resize(); spawn();
  window.addEventListener('resize', function() { resize(); spawn(); });

  var visObs = new IntersectionObserver(function(entries) {
    entries.forEach(function(e) { e.isIntersecting ? start() : stop(); });
  }, { threshold: 0.05 });
  visObs.observe(canvas.parentElement);
}

/* ── Boot all techy features ─────────────────────────────────── */
(function bootTechy() {
  function run() {
    initMatrixRain();
    initHeroTypewriter();
    initTerminal();
    initSkillBars();
    initNodeCanvas();
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', run);
  } else {
    run();
  }
})();

/* ── Settings & Branding (site-wide) ─────────────────────────────
   Lets the user set a logo (URL or uploaded data: URL), site/app name,
   and accent color. Persisted to localStorage and applied live on every
   page. CSP-safe: no inline handlers; uploaded logos are data: URLs.   */
(function brandingModule() {
  var KEY = 'jr_branding';
  function safeLogo(u) { u = (u || '').trim(); return /^(https?:\/\/|data:image\/)/i.test(u) ? u : ''; }
  function load() { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } }
  function save(b) { localStorage.setItem(KEY, JSON.stringify(b)); }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function apply() {
    var b = load();
    var brand = document.querySelector('.navbar-brand');
    if (brand) {
      var logo = safeLogo(b.logo_url), name = b.site_name;
      if (logo) {
        brand.innerHTML = '<img src="' + esc(logo) + '" alt="logo" style="height:30px;width:auto;object-fit:contain;vertical-align:middle">'
          + (name ? ' <span class="fw-bold align-middle">' + esc(name) + '</span>' : '');
      } else if (name) {
        brand.innerHTML = '<span class="fw-bold">' + esc(name) + '</span>';
      }
    }
    if (b.accent) {
      document.documentElement.style.setProperty('--bs-primary', b.accent);
      document.documentElement.style.setProperty('--brand-accent', b.accent);
    }
    injectNav();
  }

  function injectNav() {
    var list = document.querySelector('.navbar-nav');
    if (list && !document.getElementById('nav-settings-link')) {
      var li = document.createElement('li');
      li.className = 'nav-item'; li.id = 'nav-settings-link';
      li.innerHTML = '<a class="nav-link" href="settings.html">Settings</a>';
      list.appendChild(li);
    }
  }

  function brandToast(msg, kind) {
    var t = document.createElement('div');
    t.textContent = msg;
    t.style.cssText = 'position:fixed;bottom:20px;right:20px;background:' + (kind === 'error' ? '#dc3545' : 'var(--bs-primary,#ff5811)')
      + ';color:#fff;padding:10px 16px;border-radius:8px;z-index:9999;box-shadow:0 8px 24px rgba(0,0,0,.35);font-weight:600';
    document.body.appendChild(t);
    setTimeout(function () { t.style.opacity = '0'; t.style.transition = 'opacity .3s'; setTimeout(function () { t.remove(); }, 320); }, 2400);
  }

  function initSettingsPage() {
    var root = document.getElementById('branding-settings');
    if (!root) return;
    var b = load();
    var nameEl = root.querySelector('[data-b="site_name"]');
    var urlEl = root.querySelector('[data-b="logo_url"]');
    var accentEl = root.querySelector('[data-b="accent"]');
    var fileEl = root.querySelector('[data-b="file"]');
    var prevImg = root.querySelector('[data-prev-img]');
    var prevName = root.querySelector('[data-prev-name]');
    nameEl.value = b.site_name || '';
    urlEl.value = b.logo_url || '';
    if (b.accent) accentEl.value = b.accent;

    function refresh() {
      var logo = safeLogo(urlEl.value);
      prevName.textContent = nameEl.value || 'JRojas';
      if (logo) { prevImg.src = logo; prevImg.style.display = ''; } else { prevImg.style.display = 'none'; }
    }
    nameEl.addEventListener('input', refresh);
    urlEl.addEventListener('input', refresh);
    fileEl.addEventListener('change', function (e) {
      var f = e.target.files[0]; if (!f) return;
      if (!/^image\//.test(f.type)) { brandToast('Please choose an image file', 'error'); return; }
      var r = new FileReader();
      r.onload = function () { urlEl.value = r.result; refresh(); };
      r.readAsDataURL(f);
    });
    root.querySelector('[data-save]').addEventListener('click', function () {
      save({ site_name: nameEl.value.trim(), logo_url: urlEl.value.trim(), accent: accentEl.value });
      apply();
      brandToast('Branding saved');
    });
    root.querySelector('[data-reset]').addEventListener('click', function () {
      if (!confirm('Reset branding to defaults?')) return;
      localStorage.removeItem(KEY);
      location.reload();
    });
    refresh();
  }

  function run() { apply(); initSettingsPage(); }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', run);
  } else { run(); }
})();
