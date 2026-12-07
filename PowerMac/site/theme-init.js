// Applies the site-wide light/dark preference before first paint (external file: CSP has no 'unsafe-inline').
document.documentElement.setAttribute('data-bs-theme', localStorage.getItem('bsTheme') || 'dark');
