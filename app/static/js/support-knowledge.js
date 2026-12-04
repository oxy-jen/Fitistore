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
      const toolsMenu = control.closest(".support-knowledge-topbar-tools");
      if (toolsMenu) toolsMenu.open = false;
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

  const previewForms = Array.from(
    document.querySelectorAll("form[data-support-knowledge-live-preview]"),
  );
  const previewText = (parent, label, value) => {
    const block = document.createElement("p");
    const heading = document.createElement("strong");
    heading.textContent = `${label}: `;
    block.append(heading, document.createTextNode(value || "None"));
    parent.append(block);
  };

  const renderKnowledgePreview = (output, result) => {
    output.replaceChildren();
    const faqMatches = result.faq_matches || [];
    const unansweredMatches = result.unanswered_matches || [];
    if (!faqMatches.length && !unansweredMatches.length) {
      output.textContent = "No similar FAQ or unanswered question was found in the current knowledge library.";
      return;
    }

    const intro = document.createElement("p");
    intro.textContent = "Review these existing entries before saving. Similarity is a warning for human review, not an automatic conflict decision.";
    output.append(intro);

    if (faqMatches.length) {
      const heading = document.createElement("h3");
      heading.textContent = "Similar FAQs and existing answers";
      output.append(heading);
      for (const match of faqMatches) {
        const card = document.createElement("article");
        card.className = "support-knowledge-preview-match";
        const title = document.createElement("h4");
        title.textContent = match.title || match.question;
        const status = document.createElement("span");
        status.className = `support-knowledge-status ${match.is_active ? "is-reviewed" : "is-new"}`;
        status.textContent = match.status || "Unknown";
        title.append(" ", status);
        card.append(title);
        previewText(card, "Existing question", match.question);
        previewText(card, "Topic", match.topic);
        previewText(card, "Match", `${(match.signals || []).join(" · ")}${match.score ? ` · ${Math.round(match.score * 100)}% (${match.match_method})` : ""}`);
        if (match.matched_phrase) previewText(card, "Matched wording", match.matched_phrase);
        if ((match.matched_keywords || []).length) {
          previewText(card, "Existing keywords", match.matched_keywords.join(", "));
        }
        if ((match.matched_input_keywords || []).length) {
          previewText(card, "Your keywords already appear in", match.matched_input_keywords.join(", "));
        }
        if (match.potential_conflict) {
          const warning = document.createElement("p");
          warning.className = "support-knowledge-preview-warning";
          warning.textContent = "This question may already be answered differently. Compare the approved answer before creating another intent.";
          card.append(warning);
        }
        previewText(card, "Existing answer", match.answer);
        output.append(card);
      }
    }

    if (unansweredMatches.length) {
      const heading = document.createElement("h3");
      heading.textContent = "Previously reported unanswered questions";
      output.append(heading);
      const list = document.createElement("ul");
      for (const match of unansweredMatches) {
        const item = document.createElement("li");
        item.textContent = `${match.question} — reported ${match.occurrences} ${match.occurrences === 1 ? "time" : "times"}${match.exact_match ? " · exact match" : ` · ${Math.round(match.score * 100)}% similar`}`;
        list.append(item);
      }
      output.append(list);
    }
  };

  previewForms.forEach((form) => {
    const output = form.querySelector("[data-support-knowledge-preview-result]");
    const questionField = form.querySelector('[name="question"]');
    if (!output || !questionField) return;

    let timer;
    let activeController;
    let requestVersion = 0;
    const preview = async () => {
      const version = requestVersion;
      const question = questionField.value.trim();
      if (question.length < 3) {
        output.replaceChildren();
        output.textContent = question
          ? "Enter at least 3 characters to check existing knowledge."
          : "Start typing a question to check existing FAQs and unanswered requests.";
        form.removeAttribute("aria-busy");
        return;
      }

      const value = (name) => {
        const field = form.querySelector(`[name="${name}"]`);
        return field ? field.value : "";
      };
      const csrfToken = value("csrf_token");
      activeController = new AbortController();
      output.textContent = "Checking existing FAQs, keywords, answers, and unanswered questions…";
      form.setAttribute("aria-busy", "true");

      try {
        const response = await fetch(form.dataset.previewEndpoint, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfToken,
          },
          signal: activeController.signal,
          body: JSON.stringify({
            question,
            variations: value("variations"),
            keywords: value("keywords"),
            answer: value("answer"),
            faq_id: form.dataset.previewFaqId || "",
            unknown_id: form.dataset.previewUnknownId || "",
          }),
        });
        const result = await response.json();
        if (version !== requestVersion) return;
        if (!response.ok) {
          output.textContent = result.error || "Existing knowledge could not be checked. Please try again.";
          return;
        }
        renderKnowledgePreview(output, result);
      } catch (error) {
        if (version !== requestVersion || error.name === "AbortError") return;
        output.textContent = "Existing knowledge could not be checked. Please try again.";
      } finally {
        if (version === requestVersion) {
          form.removeAttribute("aria-busy");
        }
      }
    };

    const schedulePreview = () => {
      window.clearTimeout(timer);
      requestVersion += 1;
      if (activeController) activeController.abort();
      timer = window.setTimeout(preview, 300);
    };

    form.addEventListener("input", schedulePreview);
    form.addEventListener("change", schedulePreview);
    form.addEventListener("submit", () => {
      window.clearTimeout(timer);
      if (activeController) activeController.abort();
    });
    const enclosingDetails = form.closest("details");
    if (enclosingDetails) {
      enclosingDetails.addEventListener("toggle", () => {
        if (enclosingDetails.open) schedulePreview();
      });
    }
  });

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
