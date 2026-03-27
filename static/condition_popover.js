(() => {
  const VIEWPORT_MARGIN = 8;
  const OFFSET_Y = 8;
  let active = null;

  function positionPopover(hitEl, popoverEl) {
    popoverEl.classList.add("is-open");
    popoverEl.style.visibility = "hidden";
    popoverEl.style.left = "0px";
    popoverEl.style.top = "0px";

    const hitRect = hitEl.getBoundingClientRect();
    const popRect = popoverEl.getBoundingClientRect();

    let left = hitRect.left;
    if (left + popRect.width > window.innerWidth - VIEWPORT_MARGIN) {
      left = window.innerWidth - popRect.width - VIEWPORT_MARGIN;
    }
    if (left < VIEWPORT_MARGIN) {
      left = VIEWPORT_MARGIN;
    }

    let top = hitRect.bottom + OFFSET_Y;
    if (top + popRect.height > window.innerHeight - VIEWPORT_MARGIN) {
      top = hitRect.top - popRect.height - OFFSET_Y;
    }
    if (top < VIEWPORT_MARGIN) {
      top = VIEWPORT_MARGIN;
    }

    popoverEl.style.left = `${Math.round(left)}px`;
    popoverEl.style.top = `${Math.round(top)}px`;
    popoverEl.style.visibility = "visible";
  }

  function hideActive() {
    if (!active) {
      return;
    }
    active.popover.classList.remove("is-open");
    active = null;
  }

  function showFor(hitEl) {
    const popoverEl = hitEl.querySelector(".condition-popover");
    if (!popoverEl) {
      return;
    }
    if (active && active.hit !== hitEl) {
      hideActive();
    }
    active = { hit: hitEl, popover: popoverEl };
    positionPopover(hitEl, popoverEl);
  }

  function bind(hitEl) {
    hitEl.addEventListener("mouseenter", () => showFor(hitEl));
    hitEl.addEventListener("mouseleave", () => {
      if (active && active.hit === hitEl) {
        hideActive();
      }
    });
  }

  function repositionActive() {
    if (!active) {
      return;
    }
    positionPopover(active.hit, active.popover);
  }

  function init() {
    document.querySelectorAll(".source-hit").forEach(bind);
    window.addEventListener("scroll", repositionActive, true);
    window.addEventListener("resize", repositionActive);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
