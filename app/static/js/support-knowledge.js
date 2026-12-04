(() => {
  document.addEventListener("submit", (event) => {
    const form = event.target.closest("form[data-confirm]");
    if (form && !window.confirm(form.dataset.confirm)) event.preventDefault();
  });

  const dashboard = document.querySelector("[data-support-knowledge-dashboard]");
  if (dashboard) {
    const panels = Array.from(dashboard.querySelectorAll("[data-support-knowledge-panel]"));
    const controls = Array.from(dashboard.querySelectorAll("[data-support-knowledge-target]"));
    const storageKey = "fity-support-knowledge-panel";
    const activatePanel = (panelId, remember) => {
      const activePanel = panels.find((panel) => panel.id === panelId);
      if (!activePanel) return;

      panels.forEach((panel) => {
        panel.hidden = panel !== activePanel;
      });
      controls.forEach((control) => {
        const isActive = control.dataset.supportKnowledgeTarget === panelId;
        control.classList.toggle("is-active", isActive);
        if (isActive) control.setAttribute("aria-current", "page");
        else control.removeAttribute("aria-current");
      });

      if (remember) {
        try {
          window.sessionStorage.setItem(storageKey, panelId);
        } catch (error) {
          // Panel switching still works when browser storage is unavailable.
        }
      }

      const dashboardTop = dashboard.getBoundingClientRect().top + window.scrollY;
      if (window.scrollY > dashboardTop) window.scrollTo(0, dashboardTop);
    };

    dashboard.addEventListener("click", (event) => {
      const control = event.target.closest("[data-support-knowledge-target]");
      if (!control || !dashboard.contains(control)) return;
      activatePanel(control.dataset.supportKnowledgeTarget, true);
    });

    let rememberedPanel = "";
    try {
      rememberedPanel = window.sessionStorage.getItem(storageKey) || "";
    } catch (error) {
      // Fall back to the server-provided starting panel.
    }
    activatePanel(
      panels.some((panel) => panel.id === rememberedPanel)
        ? rememberedPanel
        : dashboard.dataset.initialPanel,
      false,
    );
  }

  const form = document.querySelector("[data-support-knowledge-playground]");
  const output = document.querySelector("[data-support-knowledge-playground-result]");
  if (!form || !output) return;

  const actionLabels = {
    answer_only: "Answer only",
    show_products: "Show live product cards",
    verify_order: "Start verified order lookup",
    connect_to_agent: "Offer customer-care handoff",
    call_support: "Show click-to-call support",
  };

  const addTextBlock = (parent, label, value) => {
    const block = document.createElement("p");
    const heading = document.createElement("strong");
    heading.textContent = `${label}: `;
    block.append(heading, document.createTextNode(value || "None"));
    parent.append(block);
  };

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = form.querySelector('button[type="submit"]');
    const data = new FormData(form);
    output.replaceChildren();
    output.textContent = "Testing approved knowledge…";
    form.setAttribute("aria-busy", "true");
    if (submit) submit.disabled = true;

    try {
      const response = await fetch(form.dataset.endpoint, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": String(data.get("csrf_token") || ""),
        },
        body: JSON.stringify({
          topic: data.get("topic"),
          question: data.get("question"),
        }),
      });
      const result = await response.json();
      output.replaceChildren();
      if (!response.ok) {
        output.textContent = result.error || "The playground could not evaluate this question.";
        return;
      }

      addTextBlock(output, "Intent", result.intent);
      addTextBlock(output, "Language", result.language);
      addTextBlock(output, "Confidence", `${Math.round((result.confidence || 0) * 100)}%`);
      addTextBlock(output, "Fallback reason", result.fallback_reason);
      addTextBlock(output, "Preview answer", result.answer);

      if (result.needs_clarification) {
        addTextBlock(
          output,
          "Resolution",
          "Ask the customer to choose a topic before taking an action.",
        );
        const candidates = document.createElement("ul");
        for (const match of result.clarification_candidates || []) {
          const item = document.createElement("li");
          item.textContent = `${match.title} — ${match.question} (${Math.round(match.score * 100)}%)`;
          candidates.append(item);
        }
        output.append(candidates);
      }

      const matches = document.createElement("ul");
      for (const match of result.matches || []) {
        const item = document.createElement("li");
        item.textContent = `${match.title} — ${Math.round(match.score * 100)}% (${match.match_method}) · ${actionLabels[match.action_type] || actionLabels.answer_only}`;
        matches.append(item);
      }
      if (!matches.childElementCount) {
        const item = document.createElement("li");
        item.textContent = "No matching approved entries.";
        matches.append(item);
      }
      if (!result.needs_clarification) output.append(matches);
      if ((result.conflicts || []).length) {
        addTextBlock(output, "Conflicts", result.conflicts.map((pair) => pair.join(" <-> ")).join(", "));
      }
    } catch (error) {
      output.replaceChildren();
      output.textContent = "The playground request failed. Please try again.";
    } finally {
      form.removeAttribute("aria-busy");
      if (submit) submit.disabled = false;
    }
  });
})();
