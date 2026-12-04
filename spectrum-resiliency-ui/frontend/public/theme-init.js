// Apply the saved theme and density before first paint (external file so the CSP can stay script-src 'self').
// Light is the default (design guide: base #F5F5F5, cards #FFFFFF); the toggle swaps to the dark token set. Release 1.22 resets a saved choice once (rs_theme_v 3). Release 1.12 resets an earlier saved choice to dark once (rs_theme_v); after that a switch to
// light is remembered as before.
try {
  if (localStorage.getItem('rs_theme_v') !== '3') { localStorage.setItem('rs_theme', 'light'); localStorage.setItem('rs_theme_v', '3') }
  // Palettes are built in: blue until a workspace sets its own (see usePaletteFor in controls.tsx).
  document.documentElement.setAttribute('data-palette', 'blue');
  var t = localStorage.getItem('rs_theme');
  if (t === 'dark') document.documentElement.classList.add('dark');
  if (localStorage.getItem('so_density') === 'compact') document.documentElement.classList.add('density-compact');
} catch (e) { document.documentElement.setAttribute('data-palette', 'blue') }
