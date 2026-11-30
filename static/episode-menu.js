(() => {
  const gap = 4;
  const edge = 8;

  function positionMenu() {
    const menu = document.querySelector('.episode-tools:popover-open');
    if (!menu) return;

    const button = menu.previousElementSibling.getBoundingClientRect();
    const { clientWidth: width, clientHeight: height } = document.documentElement;
    if (button.bottom <= 0 || button.top >= height) {
      menu.hidePopover();
      return;
    }

    const below = height - edge - button.bottom - gap;
    const above = button.top - gap - edge;
    const fullHeight = menu.scrollHeight + menu.offsetHeight - menu.clientHeight;
    const opensUp = fullHeight > below && above > below;
    menu.style.maxHeight = `${Math.max(0, opensUp ? above : below)}px`;
    menu.style.top = `${opensUp ? button.top - gap - menu.offsetHeight : button.bottom + gap}px`;
    menu.style.left = `${Math.max(edge, Math.min(button.right, width - edge) - menu.offsetWidth)}px`;
  }

  // Delegate so rows replaced by HTMX need no initialization.
  document.addEventListener('beforetoggle', event => {
    if (event.newState === 'open' && event.target.matches('.episode-tools')) {
      requestAnimationFrame(positionMenu);
    }
  }, true);
  document.addEventListener('scroll', positionMenu, { capture: true, passive: true });
  window.addEventListener('resize', positionMenu);
  document.addEventListener('htmx:afterSettle', positionMenu);
})();
