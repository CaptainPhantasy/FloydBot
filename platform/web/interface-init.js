// Apply this browser's saved presentation before the page is painted.
try {
  document.documentElement.dataset.interface = localStorage.getItem('floydbot-interface') === 'text' ? 'text' : 'visual';
} catch {
  document.documentElement.dataset.interface = 'visual';
}
