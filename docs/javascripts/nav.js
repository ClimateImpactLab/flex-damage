// The diagnostics of the latest release open in the left menu on wide screens; older releases stay closed unless
// one of their pages is open. Material keeps a section open only when a page of it is shown.
document$.subscribe(() => {
  if (!window.matchMedia("(min-width: 76.25em)").matches) return;
  const toggles = [...document.querySelectorAll(".md-nav--primary input.md-nav__toggle")].filter((input) => {
    const label = document.querySelector(`label[for="${input.id}"]`);
    return label && label.textContent.trim().startsWith("Diagnostics ");
  });
  if (toggles.length && !toggles.slice(1).some((input) => input.checked)) toggles[0].checked = true;
});
