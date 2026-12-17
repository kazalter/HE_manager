;(function () {
  var design = 'astryx'
  var mode = 'dark'
  var theme = 'midnight'
  try {
    if (localStorage.getItem('he-manager-design') === 'classic') design = 'classic'
    var storedMode = localStorage.getItem('he-manager-color-mode')
    if (storedMode === 'light' || storedMode === 'system') mode = storedMode
    var storedTheme = localStorage.getItem('he-manager-theme')
    if (['midnight', 'sakura', 'forest', 'amber'].indexOf(storedTheme) !== -1) theme = storedTheme
  } catch (_) { /* Keep the existing dark default. */ }
  if (mode === 'system') mode = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  document.documentElement.dataset.design = design
  document.documentElement.dataset.colorMode = mode
  document.documentElement.dataset.theme = theme
  document.querySelector('meta[name="color-scheme"]').content = mode
  if (design === 'astryx') document.querySelector('meta[name="theme-color"]').content = mode === 'light' ? '#f1f1f1' : '#1b1b1b'
  else if (mode === 'light') document.querySelector('meta[name="theme-color"]').content = '#f5f6fa'
})()
