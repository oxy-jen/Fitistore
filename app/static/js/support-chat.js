/* From Uiverse.io by vinodjangid07 - https://uiverse.io/vinodjangid07/nervous-gecko-43
   MIT License, Copyright (c) vinodjangid07 (Vinod Jangid) */
(() => {
  const root = document.querySelector('[data-support-widget]');
  if (!root) return;

  const launcher = document.querySelector('[data-support-launcher]');
  const panel = root.querySelector('[data-support-panel]');
  const closeButton = root.querySelector('[data-support-close]');
  const closeConfirm = root.querySelector('[data-support-close-confirm]');
  const confirmCancelButton = root.querySelector('[data-support-confirm-cancel]');
  const confirmLeaveButton = root.querySelector('[data-support-confirm-leave]');
  const settingsToggle = root.querySelector('[data-support-settings-toggle]');
  const settingsMenu = root.querySelector('[data-support-settings-menu]');
  const settingsStatus = root.querySelector('[data-support-settings-status]');
  const downloadTranscript = root.querySelector('[data-support-download]');
  const maximizeButton = root.querySelector('[data-support-maximize]');
  const notificationsToggle = root.querySelector('[data-support-notifications]');
  const presenceIndicator = root.querySelector('[data-support-presence]');
  const agentName = root.querySelector('[data-support-agent-name]');
  const agentAvatar = root.querySelector('[data-support-agent-avatar]');
  const statusPill = root.querySelector('[data-support-status-pill]');
  const statusLabel = root.querySelector('[data-support-status-label]');
  const topics = root.querySelector('[data-support-topics]');
  const thread = root.querySelector('[data-support-thread]');
  const topicLabel = root.querySelector('[data-support-topic-label]');
  const assignment = root.querySelector('[data-support-assignment]');
  const messages = root.querySelector('[data-support-messages]');
  const scrollArea = root.querySelector('[data-support-scroll]');
  const form = root.querySelector('[data-support-compose]');
  const textarea = form.querySelector('textarea');
  const loader = root.querySelector('[data-support-loader]');
  const loaderTitle = root.querySelector('[data-support-loader-title]');
  const error = root.querySelector('[data-support-error]');
  const typing = root.querySelector('[data-support-typing]');
  const botTyping = root.querySelector('[data-support-bot-typing]');
  const availability = root.querySelector('[data-support-availability]');
  const loaderMessage = root.querySelector('[data-support-loader-message]');
  const restartButton = root.querySelector('[data-support-restart]');
  const ratingForm = root.querySelector('[data-support-rating]');
  const ratingThanks = root.querySelector('[data-support-rating-thanks]');
  const quickReplies = root.querySelector('[data-support-quick-replies]');
  const signInGate = root.querySelector('[data-support-signin]');
  const prechat = root.querySelector('[data-support-prechat]');
  const prechatForm = root.querySelector('[data-support-first-form]');
  const prechatError = root.querySelector('[data-support-prechat-error]');
  const prechatTyping = root.querySelector('[data-support-prechat-typing]');
  const topicPrompt = root.querySelector('[data-support-topic-prompt]');
  const suggestions = root.querySelector('[data-support-suggestions]');
  const fileInput = root.querySelector('[data-support-file]');
  const attachmentPreview = root.querySelector('[data-support-attachment-preview]');
  const attachmentName = root.querySelector('[data-support-attachment-name]');
  const uploading = root.querySelector('[data-support-uploading]');
  const removeAttachment = root.querySelector('[data-support-remove-attachment]');
  const emojiToggle = root.querySelector('[data-support-emoji-toggle]');
  const emojiPicker = root.querySelector('[data-support-emoji-picker]');
  const firstNameInput = prechatForm.elements.first_name;
  const lastNameInput = prechatForm.elements.last_name;
  const firstMessageInput = prechatForm.elements.body;
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const fallbackAvatar = root.dataset.supportFallbackAvatar;
  const cookieNotice = document.querySelector('[data-cookie-notice]');
  const topicNames = {
    general: 'General help',
    orders: 'Orders',
    payments: 'Payments',
    delivery: 'Delivery and collection',
    returns: 'Returns',
    products: 'Products',
  };
  const isReassuranceMessage = (message) => (
    message?.sender_name === 'FityStores Assistant'
    && /^(?:We're still here!|Thank you for waiting!|We appreciate your patience!)/.test(message.body || '')
  );
  const queueWaitMessages = [
    'Looking for the next available agent…',
    'Checking who’s ready to help…',
    'Your place in line is saved…',
    'Connecting you as soon as someone’s free…',
  ];
  const topicPrompts = {
    general: {
      prompt: 'What would you like help with today?',
      suggestions: ['I need help with an order.', 'I have a question about FityStores.'],
    },
    orders: {
      prompt: 'What would you like to know about your order?',
      suggestions: ['I already placed an order.', 'I need help placing an order.'],
    },
    payments: {
      prompt: 'Is this about confirming a payment or choosing how to pay?',
      suggestions: ['I need help confirming my payment.', 'What payment methods can I use?'],
    },
    delivery: {
      prompt: 'Would you like delivery information or help with an order on its way?',
      suggestions: ['When will my order be delivered?', 'I need help with an existing delivery.'],
    },
    returns: {
      prompt: 'What can we help with for your return or refund?',
      suggestions: ['I need help returning an item.', 'I have a question about a refund.'],
    },
    products: {
      prompt: 'What would you like to know about a product?',
      suggestions: ['Is this product available?', 'I have a question about a product.'],
    },
  };

  const isAuthenticated = root.dataset.supportAuthenticated === 'true';
  let conversation = null;
  let waitingSince = null;
  let conversationRestorePromise = null;
  let conversationRestoreComplete = false;
  let selectedTopic = null;
  let cursor = 0;
  let socket = null;
  let socketClientLoading = false;
  let socketRetryAt = 0;
  let socketUnavailable = false;
  let agentAvailable = false;
  let messageTimer = null;
  let reassuranceTimer = null;
  let queueMessageTimer = null;
  let queueMessageIndex = 0;
  let reassuranceRequestInFlight = false;
  let agentResponded = false;
  let typingTimer = null;
  let customerTyping = false;
  let loading = false;
  let sendingMessage = false;
  let customerCareRequestInProgress = false;
  let pendingMessage = null;
  let pendingInitialMessage = null;
  let notificationsEnabled = false;
  const renderedIds = new Set();
  const optimisticMessages = new Map();

  function avoidCookieNoticeOverlap() {
    root.style.removeProperty('--support-launcher-bottom');
    root.style.removeProperty('--support-launcher-left');
    root.style.removeProperty('--support-launcher-right');
    root.style.removeProperty('--support-panel-left');
    root.style.removeProperty('--support-panel-right');
    if (!cookieNotice || !document.body.contains(cookieNotice)) return;
    const cookieBounds = cookieNotice.getBoundingClientRect();
    const launcherBounds = launcher.getBoundingClientRect();
    const overlaps = launcherBounds.right > cookieBounds.left
      && launcherBounds.left < cookieBounds.right
      && launcherBounds.bottom > cookieBounds.top
      && launcherBounds.top < cookieBounds.bottom;
    if (!overlaps) return;
    if (cookieBounds.left >= launcherBounds.width + 32) {
      root.style.setProperty('--support-launcher-left', '16px');
      root.style.setProperty('--support-launcher-right', 'auto');
      root.style.setProperty('--support-panel-left', '16px');
      root.style.setProperty('--support-panel-right', 'auto');
      return;
    }
    root.style.setProperty(
      '--support-launcher-bottom',
      `${Math.ceil(window.innerHeight - cookieBounds.top + 12)}px`,
    );
  }

  window.addEventListener('resize', avoidCookieNoticeOverlap, { passive: true });
  if (cookieNotice) {
    new MutationObserver(avoidCookieNoticeOverlap).observe(document.body, { childList: true });
    window.addEventListener('load', avoidCookieNoticeOverlap, { once: true });
    window.requestAnimationFrame(avoidCookieNoticeOverlap);
  }

  async function request(url, options = {}) {
    const isFormData = typeof FormData !== 'undefined' && options.body instanceof FormData;
    const response = await fetch(url, {
      credentials: 'same-origin',
      cache: 'no-store',
      ...options,
      headers: {
        Accept: 'application/json',
        ...(options.body && !isFormData ? { 'Content-Type': 'application/json' } : {}),
        ...(options.method && options.method !== 'GET' ? { 'X-CSRFToken': csrfToken } : {}),
        ...options.headers,
      },
    });
    if (!response.headers.get('content-type')?.includes('application/json')) {
      throw new Error(response.redirected
        ? 'Your session changed. Refresh the page before using support chat.'
        : 'Support chat returned an unexpected response. Please try again.');
    }
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Support chat could not be reached. Please try again.');
    return data;
  }

  function showError(message) {
    error.textContent = message;
    error.hidden = false;
  }

  function isImageAttachment(file) {
    return file.type.startsWith('image/') || /\.(jpe?g|png|webp)$/i.test(file.name);
  }

  function clearError() {
    error.textContent = '';
    error.hidden = true;
  }

  function setOpen(open) {
    panel.hidden = !open;
    root.classList.toggle('is-open', open);
    if (!open) {
      stopQueueMessageRotation();
      settingsMenu.hidden = true;
      settingsToggle.setAttribute('aria-expanded', 'false');
    }
    launcher.setAttribute('aria-expanded', String(open));
    if (open) {
      closeButton.focus();
      refreshPresence();
      if (isAuthenticated) ensureConversationRestored();
      if (conversation) {
        ensureSocketClient();
        refreshMessages();
      }
      if (conversation?.status === 'waiting' && !loader.hidden) {
        startQueueMessageRotation();
      }
    } else {
      launcher.focus();
    }
    updateMessagePolling();
  }

  function appendMessage(message) {
    if (!message) return;
    if (isHumanAgentMessage(message)) {
      agentResponded = true;
      stopReassurancePolling();
      stopQueueMessageRotation();
      loader.hidden = true;
      typing.hidden = true;
    }
    const optimistic = message.client_message_id
      ? optimisticMessages.get(message.client_message_id)
      : null;
    if (optimistic) {
      if (message.sender_type === 'customer' && conversation?.escalation_requested) {
        waitingSince = message.created_at;
      }
      if (message.sender_type === 'customer') clearPendingOrderCodeForms();
      optimistic.replaceWith(createMessageElement(message));
      optimisticMessages.delete(message.client_message_id);
      renderedIds.add(message.id);
      scrollArea.scrollTop = scrollArea.scrollHeight;
      return;
    }
    if (renderedIds.has(message.id)) {
      if (message.order_details) {
        const existingRow = Array.from(messages.children)
          .find((item) => item.dataset.supportMessageId === String(message.id));
        const article = existingRow?.querySelector('.fity-support-message');
        if (article) appendOrderDetails(article, message.order_details);
      }
      return;
    }
    renderedIds.add(message.id);
    if (message.sender_type === 'customer') clearPendingOrderCodeForms();
    if (message.sender_type === 'customer' && conversation?.escalation_requested) {
      waitingSince = message.created_at;
    }
    if (isReassuranceMessage(message)) {
      const start = Date.parse(waitingSince || conversation?.escalation_requested_at || '');
      const sent = Date.parse(message.created_at);
      const minutesWaiting = Math.floor((sent - start) / 60000);
      const reminderMinutes = Math.floor(minutesWaiting / 2) * 2;
      if (Number.isFinite(start) && Number.isFinite(sent) && reminderMinutes >= 2) {
        const divider = document.createElement('div');
        divider.className = 'fity-support-wait-divider';
        divider.setAttribute('role', 'separator');
        divider.textContent = `After ${reminderMinutes} minutes`;
        messages.append(divider);
      }
    }
    if (isHumanAgentMessage(message)) {
      const currentAgent = conversation?.assigned_agent?.name === message.sender_name
        ? conversation.assigned_agent
        : { name: message.sender_name };
      ensureAgentJoinedAnnouncement(currentAgent);
    }
    messages.append(createMessageElement(message));
    scrollArea.scrollTop = scrollArea.scrollHeight;
    if (
      notificationsEnabled
      && document.visibilityState === 'hidden'
      && message.sender_type === 'agent'
      && message.sender_name !== 'FityStores Assistant'
      && 'Notification' in window
      && Notification.permission === 'granted'
    ) {
      try {
        new Notification(message.sender_name || 'FityStores customer care', {
          body: message.body,
          tag: `fity-support-${message.id}`,
        });
      } catch {
        notificationsEnabled = false;
        notificationsToggle.checked = false;
        settingsStatus.textContent = 'Your browser could not display this notification.';
        settingsStatus.hidden = false;
      }
    }
  }

  function createMessageElement(message) {
    const row = document.createElement('div');
    row.className = `fity-support-message-row${message.sender_type === 'customer' ? ' is-customer' : ''}`;
    row.dataset.supportMessageId = String(message.id ?? '');
    if (isHumanAgentMessage(message)) {
      row.classList.add('is-human-agent');
      row.dataset.senderName = message.sender_name || 'FityStores Agent';
    }
    const article = document.createElement('article');
    article.className = 'fity-support-message';
    const sender = document.createElement('strong');
    sender.textContent = message.sender_type === 'customer' ? 'You' : (message.sender_name || 'FityStores Agent');
    const body = document.createElement('p');
    const bodyText = (message.body || '')
      .replace(
        /^(?:Order details for customer care|Order confirmation prompt|Order confirmation accepted|Order satisfaction prompt|Order support handoff|Order support resolved):\s*/i,
        '',
      )
      .replace(/I[’']ve also shared these details with customer care and am connecting you now\./i, '');
    if (message.sender_type === 'customer') {
      body.textContent = bodyText;
    } else {
      appendMessageTextWithLinks(body, bodyText);
    }
    article.append(sender, body);
    if (message.attachment?.url) {
      let attachment = window.FitySupportMedia?.createAttachment(
        message.attachment,
        'fity-support-message-attachment',
      );
      if (!attachment) {
        attachment = document.createElement('a');
        attachment.className = 'fity-support-message-attachment';
        attachment.href = message.attachment.url;
        attachment.textContent = `📎 ${message.attachment.filename}`;
      }
      article.append(attachment);
    }
    const orderCodeForm = createOrderCodeForm(message);
    if (orderCodeForm) article.append(orderCodeForm);
    const time = document.createElement('time');
    const date = new Date(message.created_at);
    time.dateTime = Number.isNaN(date.getTime()) ? '' : date.toISOString();
    time.textContent = Number.isNaN(date.getTime())
      ? ''
      : date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    article.append(time);
    if (message.order_details) appendOrderDetails(article, message.order_details);
    if (message.product_cards) appendProductCards(article, message.product_cards);
    if (message.support_call_url) appendSupportCallAction(article, message.support_call_url);
    if (message.sender_type !== 'customer') {
      const avatar = document.createElement('img');
      avatar.className = 'fity-support-message-avatar';
      avatar.alt = '';
      avatar.setAttribute('aria-hidden', 'true');
      avatar.src = message.is_human_agent
        ? conversation?.assigned_agent?.profile_image_url || fallbackAvatar
        : fallbackAvatar;
      avatar.addEventListener('error', () => {
        if (avatar.src !== new URL(fallbackAvatar, window.location.href).href) {
          avatar.src = fallbackAvatar;
        }
      }, { once: true });
      row.append(avatar);
    }
    row.append(article);
    return row;
  }

  function appendProductCards(article, products) {
    const cards = (products || []).filter((product) => (
      product
      && typeof product.url === 'string'
      && product.url.startsWith('/')
      && !product.url.startsWith('//')
    ));
    if (!cards.length) return;

    const section = document.createElement('section');
    section.className = 'fity-support-product-cards';
    section.setAttribute('aria-label', 'Products mentioned in this reply');
    cards.slice(0, 5).forEach((product) => {
      const link = document.createElement('a');
      link.className = 'fity-support-product-card';
      link.href = product.url;

      const image = document.createElement('img');
      image.src = product.image_url || fallbackAvatar;
      image.alt = product.image_alt || `${product.name || 'Product'} image`;
      image.loading = 'lazy';
      image.addEventListener('error', () => {
        if (image.src !== new URL(fallbackAvatar, window.location.href).href) {
          image.src = fallbackAvatar;
        }
      }, { once: true });

      const copy = document.createElement('span');
      copy.className = 'fity-support-product-card-copy';
      const name = document.createElement('strong');
      name.textContent = product.name || 'View product';
      const action = document.createElement('small');
      action.textContent = 'View product details';
      copy.append(name, action);
      link.append(image, copy);
      section.append(link);
    });

    const time = article.querySelector('time');
    article.insertBefore(section, time || null);
  }

  function appendSupportCallAction(article, url) {
    if (typeof url !== 'string' || !/^tel:\+?\d{7,15}$/.test(url)) return;
    const link = document.createElement('a');
    link.className = 'fity-support-call-action';
    link.href = url;
    link.textContent = 'Call Fity Stores';
    link.setAttribute('aria-label', 'Call Fity Stores support');
    const time = article.querySelector('time');
    article.insertBefore(link, time || null);
  }

  function appendMessageTextWithLinks(element, text) {
    const pattern = /https?:\/\/[^\s<>"']+|\/(?!\/)[^\s<>"']+/gi;
    let cursor = 0;
    let match;
    while ((match = pattern.exec(text))) {
      let candidate = match[0];
      let trailing = '';
      while (/[.,!?;:)\]}]$/.test(candidate)) {
        trailing = candidate.slice(-1) + trailing;
        candidate = candidate.slice(0, -1);
      }
      if (!candidate) continue;

      const start = match.index;
      element.append(document.createTextNode(text.slice(cursor, start)));
      let safeHref = '';
      if (candidate.startsWith('/') && !candidate.startsWith('//')) {
        safeHref = candidate;
      } else {
        try {
          const parsed = new URL(candidate);
          if (
            ['http:', 'https:'].includes(parsed.protocol)
            && !parsed.username
            && !parsed.password
          ) {
            safeHref = parsed.href;
          }
        } catch {
          safeHref = '';
        }
      }
      if (safeHref) {
        const link = document.createElement('a');
        link.href = safeHref;
        link.textContent = candidate;
        if (/^https?:\/\//i.test(candidate)) {
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
        }
        element.append(link);
      } else {
        element.append(document.createTextNode(candidate));
      }
      if (trailing) element.append(document.createTextNode(trailing));
      cursor = start + match[0].length;
    }
    element.append(document.createTextNode(text.slice(cursor)));
  }

  function clearPendingOrderCodeForms() {
    messages.querySelectorAll('[data-support-order-code-form]').forEach((formElement) => {
      formElement.remove();
    });
  }

  function createOrderCodeForm(message) {
    if (
      message.sender_type !== 'agent'
      || message.sender_name !== 'FityStores Assistant'
      || conversation?.status !== 'waiting'
      || conversation?.escalation_requested
    ) return null;

    const body = (message.body || '').toLowerCase();
    const step = body.includes('please enter your private tracking code')
      ? 'tracking_token'
      : body.includes('please enter your order reference')
        ? 'reference'
        : null;
    if (!step) return null;

    const formElement = document.createElement('form');
    formElement.className = 'fity-support-order-code-form';
    formElement.dataset.supportOrderCodeForm = step;
    formElement.setAttribute(
      'aria-label',
      step === 'reference' ? 'Enter your order reference' : 'Enter your private tracking code',
    );

    const stepLabel = document.createElement('strong');
    stepLabel.className = 'fity-support-order-code-step';
    stepLabel.textContent = step === 'reference' ? 'Step 1 of 2' : 'Step 2 of 2';

    const label = document.createElement('label');
    label.textContent = step === 'reference' ? 'Order reference' : 'Private Tracking Code';
    const input = document.createElement('input');
    input.id = `fity-support-order-code-${step}-${String(message.id).replace(/[^a-z0-9_-]/gi, '')}`;
    input.name = step;
    input.type = 'text';
    input.required = true;
    input.maxLength = step === 'reference' ? 24 : 96;
    input.autocomplete = 'off';
    input.autocapitalize = 'off';
    input.spellcheck = false;
    input.pattern = step === 'reference' ? '[A-Za-z0-9-]{1,24}' : '[A-Za-z0-9_-]{1,96}';
    input.placeholder = step === 'reference'
      ? 'e.g. FITYSTORES-260501-ABC123'
      : 'Paste your private tracking code';

    const instructions = document.createElement('small');
    instructions.className = 'fity-support-order-code-help';
    instructions.id = `${input.id}-help`;
    instructions.textContent = step === 'reference'
      ? 'Find it in your order confirmation email or text, or in your account under Orders.'
      : 'Find it on your confirmation page or email. Enter only the code, not the full link.';
    input.setAttribute('aria-describedby', instructions.id);
    label.append(input);

    const submit = document.createElement('button');
    submit.type = 'submit';
    submit.textContent = step === 'reference' ? 'Continue to tracking code' : 'Verify order details';

    formElement.append(stepLabel, label, instructions, submit);
    formElement.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (!formElement.reportValidity() || sendingMessage) return;
      if (conversation?.status !== 'waiting' || conversation?.escalation_requested) {
        formElement.remove();
        return;
      }
      input.disabled = true;
      submit.disabled = true;
      const sent = await sendCustomerMessage(input.value.trim());
      if (!sent) {
        input.disabled = false;
        submit.disabled = false;
        input.focus();
      }
    });
    return formElement;
  }

  function appendOrderDetails(article, order) {
    if (article.querySelector('[data-support-order-summary]')) return;
    const card = document.createElement('section');
    card.className = 'fity-support-order-summary';
    card.dataset.supportOrderSummary = '';
    card.setAttribute('aria-label', 'Verified order progress and items');

    const heading = document.createElement('h3');
    heading.textContent = 'Order progress';
    card.append(heading);

    const reference = document.createElement('p');
    reference.className = 'fity-support-order-reference';
    reference.textContent = `Order ${order.reference}`;
    card.append(reference);

    const orderStatus = document.createElement('p');
    orderStatus.className = 'fity-support-order-status';
    orderStatus.textContent = `${order.status} · Payment: ${order.payment_status}`;
    card.append(orderStatus);

    const progress = document.createElement('ol');
    progress.className = 'fity-support-order-progress';
    progress.setAttribute('aria-label', 'Order progress steps');
    (order.progress || []).forEach((step) => {
      const item = document.createElement('li');
      item.className = `is-${step.state || 'upcoming'}`;
      const marker = document.createElement('span');
      marker.className = 'fity-support-order-progress-marker';
      marker.setAttribute('aria-hidden', 'true');
      const copy = document.createElement('span');
      copy.className = 'fity-support-order-progress-copy';
      const title = document.createElement('strong');
      title.textContent = step.label || 'Order update';
      const state = document.createElement('small');
      const date = step.updated_at ? new Date(step.updated_at) : null;
      state.textContent = step.updated_at && date && !Number.isNaN(date.getTime())
        ? `${step.state_label || 'Updated'} · ${date.toLocaleDateString()}`
        : (step.state_label || 'Pending');
      copy.append(title, state);
      item.append(marker, copy);
      progress.append(item);
    });
    card.append(progress);

    const itemsHeading = document.createElement('h4');
    itemsHeading.textContent = 'Items in this order';
    card.append(itemsHeading);
    const itemList = document.createElement('ul');
    itemList.className = 'fity-support-order-items';
    (order.items || []).forEach((orderItem) => {
      const item = document.createElement('li');
      item.className = 'fity-support-order-item';
      const image = document.createElement('img');
      image.src = orderItem.image_url || fallbackAvatar;
      image.alt = orderItem.image_alt || `${orderItem.name || 'Product'} image`;
      image.loading = 'lazy';
      image.addEventListener('error', () => {
        if (image.src !== new URL(fallbackAvatar, window.location.href).href) {
          image.src = fallbackAvatar;
        }
      }, { once: true });

      const copy = document.createElement('div');
      copy.className = 'fity-support-order-item-copy';
      const name = document.createElement('strong');
      name.textContent = `${orderItem.name || 'Product'}${orderItem.quantity ? ` × ${orderItem.quantity}` : ''}`;
      copy.append(name);
      if (orderItem.variant) {
        const variant = document.createElement('small');
        variant.textContent = orderItem.variant;
        copy.append(variant);
      }
      const description = document.createElement('p');
      description.textContent = orderItem.description || 'Product description is not available.';
      copy.append(description);
      item.append(image, copy);
      itemList.append(item);
    });
    if (itemList.childElementCount) {
      card.append(itemList);
    } else {
      const empty = document.createElement('p');
      empty.className = 'fity-support-order-empty';
      empty.textContent = 'Item details are not available for this order.';
      card.append(empty);
    }

    const decision = document.createElement('p');
    decision.className = 'fity-support-order-decision';
    decision.textContent = 'Does this look like the correct order? Reply Yes if it is, or No if it isn’t.';
    card.append(decision);

    const time = article.querySelector('time');
    article.insertBefore(card, time || null);
  }

  function ensureAgentJoinedAnnouncement(agent) {
    if (!conversation) return;
    const name = agent?.name || conversation.assigned_agent?.name || conversation.assigned;
    if (!name) return;
    const key = `${conversation.id}:${name}`;
    const existing = Array.from(messages.querySelectorAll('[data-support-agent-joined]'))
      .find((item) => item.dataset.agentKey === key);
    const avatarUrl = agent?.profile_image_url || fallbackAvatar;
    if (existing) {
      const existingAvatar = existing.querySelector('[data-support-agent-avatar]');
      if (existingAvatar && existingAvatar.getAttribute('src') !== avatarUrl) {
        existingAvatar.src = avatarUrl;
      }
      return;
    }

    const notice = document.createElement('div');
    notice.className = 'fity-support-agent-joined';
    notice.dataset.supportAgentJoined = '';
    notice.dataset.agentKey = key;
    notice.setAttribute('role', 'note');
    const avatar = document.createElement('img');
    avatar.className = 'fity-support-message-avatar';
    avatar.dataset.supportAgentAvatar = '';
    avatar.alt = '';
    avatar.setAttribute('aria-hidden', 'true');
    avatar.src = avatarUrl;
    avatar.addEventListener('error', () => {
      const fallbackUrl = new URL(fallbackAvatar, window.location.href).href;
      if (avatar.src !== fallbackUrl) avatar.src = fallbackAvatar;
    }, { once: true });

    const copy = document.createElement('span');
    copy.className = 'fity-support-agent-joined-copy';
    const agentName = document.createElement('strong');
    agentName.textContent = name;
    const joinedText = document.createElement('small');
    joinedText.textContent = 'joined the conversation';
    copy.append(agentName, joinedText);
    notice.append(avatar, copy);

    const firstMessageFromAgent = Array.from(messages.querySelectorAll('.is-human-agent'))
      .find((row) => row.dataset.senderName === name);
    if (firstMessageFromAgent) {
      messages.insertBefore(notice, firstMessageFromAgent);
    } else {
      messages.append(notice);
    }
    scrollArea.scrollTop = scrollArea.scrollHeight;
  }

  function appendOptimisticMessage(body, clientMessageId) {
    const article = createMessageElement({
      id: `pending-${clientMessageId}`,
      sender_type: 'customer',
      sender_name: 'You',
      body,
      created_at: new Date().toISOString(),
    });
    article.classList.add('is-pending');
    article.querySelector('time').textContent = 'Sending…';
    optimisticMessages.set(clientMessageId, article);
    messages.append(article);
    scrollArea.scrollTop = scrollArea.scrollHeight;
  }

  function removeOptimisticMessage(clientMessageId) {
    const article = optimisticMessages.get(clientMessageId);
    if (article) article.remove();
    optimisticMessages.delete(clientMessageId);
  }

  function isHumanAgentMessage(message) {
    return message?.sender_type === 'agent'
      && (message.is_human_agent === true || message.sender_name !== 'FityStores Assistant');
  }

  function stopQueueMessageRotation() {
    if (queueMessageTimer) window.clearTimeout(queueMessageTimer);
    queueMessageTimer = null;
    loaderMessage.classList.remove('is-changing');
  }

  function rotateQueueMessage() {
    if (
      loader.hidden
      || panel.hidden
      || conversation?.status !== 'waiting'
      || !conversation.escalation_requested
      || agentResponded
    ) {
      stopQueueMessageRotation();
      return;
    }
    loaderMessage.classList.add('is-changing');
    queueMessageTimer = window.setTimeout(() => {
      if (loader.hidden || panel.hidden || conversation?.status !== 'waiting' || agentResponded) {
        stopQueueMessageRotation();
        return;
      }
      queueMessageIndex = (queueMessageIndex + 1) % queueWaitMessages.length;
      loaderMessage.textContent = queueWaitMessages[queueMessageIndex];
      loaderMessage.classList.remove('is-changing');
      queueMessageTimer = window.setTimeout(rotateQueueMessage, 4000);
    }, 180);
  }

  function startQueueMessageRotation() {
    if (
      queueMessageTimer
      || loader.hidden
      || panel.hidden
      || agentResponded
      || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    ) return;
    queueMessageIndex = 0;
    loaderMessage.textContent = queueWaitMessages[queueMessageIndex];
    queueMessageTimer = window.setTimeout(rotateQueueMessage, 4000);
  }

  function stopReassurancePolling() {
    if (reassuranceTimer) window.clearInterval(reassuranceTimer);
    reassuranceTimer = null;
  }

  function requestReassurance() {
    const activeConversation = conversation;
    if (
      reassuranceRequestInFlight
      || !activeConversation?.escalation_requested
      || activeConversation.status === 'closed'
      || agentResponded
    ) return;
    reassuranceRequestInFlight = true;
    request(
      `/support/conversations/${encodeURIComponent(activeConversation.id)}/reassurance`,
      { method: 'POST' },
    ).then(async (data) => {
      if (conversation?.id !== activeConversation.id) return;
      if (data.agent_responded) {
        agentResponded = true;
        stopQueueMessageRotation();
        loader.hidden = true;
      }
      if (!data.active) {
        stopReassurancePolling();
        await refreshMessages();
        return;
      }
      if (data.message) {
        appendMessage(data.message);
        cursor = Math.max(cursor, data.message.id);
      }
    }).catch(() => {
      if (conversation?.id === activeConversation.id) {
        showError('We couldn’t send a waiting update. Your support chat is still active; we’ll keep checking.');
      }
    }).finally(() => {
      reassuranceRequestInFlight = false;
    });
  }

  function updateReassurancePolling() {
    if (
      !conversation?.escalation_requested
      || conversation.status === 'closed'
      || agentResponded
    ) {
      stopReassurancePolling();
      return;
    }
    if (!reassuranceTimer) {
      requestReassurance();
      reassuranceTimer = window.setInterval(requestReassurance, 15000);
    }
  }

  function updateConversation(next) {
    if (conversation?.id !== next.id) {
      waitingSince = next.escalation_requested_at || null;
      stopReassurancePolling();
      stopQueueMessageRotation();
      reassuranceRequestInFlight = false;
      agentResponded = false;
    } else if (!conversation.escalation_requested && next.escalation_requested) {
      waitingSince = next.escalation_requested_at || null;
    } else if (!next.escalation_requested) {
      waitingSince = null;
    }
    conversation = next;
    topicLabel.textContent = topicNames[next.topic] || 'General help';
    const assignedAgent = next.assigned_agent;
    agentName.textContent = assignedAgent?.name || next.assigned || 'FityStores Support';
    const avatarUrl = assignedAgent?.profile_image_url || fallbackAvatar;
    if (agentAvatar.getAttribute('src') !== avatarUrl) agentAvatar.src = avatarUrl;
    updateSupportStatus();
    presenceIndicator.classList.toggle('is-assigned', next.status === 'assigned');
    presenceIndicator.setAttribute(
      'aria-label',
      next.status === 'assigned' ? 'Customer care agent connected' : 'Customer care availability',
    );
    assignment.textContent = next.status === 'assigned'
      ? `Chatting with ${next.assigned || 'customer care'}`
      : next.status === 'closed'
        ? 'This conversation is closed'
        : next.escalation_requested
          ? 'Connecting you with customer care…'
          : 'FityStores virtual assistant';
    textarea.disabled = next.status === 'closed';
    form.querySelector('button[type="submit"]').disabled = next.status === 'closed';
    fileInput.disabled = next.status === 'closed';
    emojiToggle.disabled = next.status === 'closed';
    downloadTranscript.disabled = false;
    if (next.status === 'closed') {
      stopReassurancePolling();
      stopQueueMessageRotation();
      loader.hidden = true;
      quickReplies.replaceChildren();
      presenceIndicator.classList.add('is-assigned');
      availability.textContent = 'This chat is complete. Start another chat whenever you need us.';
      restartButton.hidden = false;
    }
    const showRatingForm = (
      next.status === 'closed'
      && !next.customer_rating
    );
    ratingForm.hidden = !showRatingForm;
    ratingThanks.hidden = !(
      next.status === 'closed'
      && next.customer_rating
    );
    if (next.status === 'assigned') {
      quickReplies.replaceChildren();
    }
    if (next.escalation_requested && next.status === 'waiting') {
      loaderTitle.textContent = 'Waiting for an agent…';
      loader.hidden = agentResponded;
      if (loader.hidden) {
        stopQueueMessageRotation();
      } else {
        startQueueMessageRotation();
      }
      quickReplies.replaceChildren();
    } else {
      stopQueueMessageRotation();
      loader.hidden = true;
    }
    if (next.status === 'assigned' && !loading && messages.childElementCount) {
      ensureAgentJoinedAnnouncement(assignedAgent || { name: next.assigned });
    }
    updateReassurancePolling();
  }

  async function refreshMessages() {
    const activeConversation = conversation;
    if (!activeConversation || loading) return;
    loading = true;
    try {
      const data = await request(`/support/conversations/${encodeURIComponent(activeConversation.id)}/messages?after=${cursor}`);
      if (conversation?.id !== activeConversation.id) return;
      updateConversation(data.conversation);
      data.messages.forEach(appendMessage);
      if (conversation.status === 'assigned') {
        ensureAgentJoinedAnnouncement(
          conversation.assigned_agent || { name: conversation.assigned },
        );
      }
      if (data.messages.length) cursor = Math.max(cursor, ...data.messages.map((message) => message.id));
    } catch (requestError) {
      if (conversation?.id === activeConversation.id) showError(requestError.message);
    } finally {
      loading = false;
    }
  }

  function updateMessagePolling() {
    if (messageTimer) window.clearInterval(messageTimer);
    messageTimer = null;
    if (!conversation || panel.hidden || socket?.connected) return;
    messageTimer = window.setInterval(() => {
      if (conversation && !panel.hidden && !socket?.connected) refreshMessages();
    }, 1000);
  }

  function joinConversation() {
    if (!socket || !conversation) return;
    socket.emit('join_conversation', {
      conversation_id: conversation.id,
      csrf_token: csrfToken,
    }, (result) => {
      if (result?.ok && result.conversation) updateConversation(result.conversation);
    });
  }

  function connectSocket() {
    if (!window.io || socket) return;
    socket = window.io('/support', {
      transports: ['polling', 'websocket'],
      reconnection: true,
      timeout: 8000,
    });
    socket.on('connect', () => {
      joinConversation();
      refreshMessages();
      updateMessagePolling();
    });
    socket.on('message', (message) => {
      if (conversation?.id === message?.conversation_id) appendMessage(message);
    });
    socket.on('assigned', (data) => {
      if (data?.conversation && data.conversation.id === conversation?.id) updateConversation(data.conversation);
    });
    socket.on('closed', (data) => {
      if (data?.conversation && data.conversation.id === conversation?.id) updateConversation(data.conversation);
    });
    socket.on('typing', (data) => {
      if (data?.conversation_id !== conversation?.id || data.sender_type === 'customer') return;
      typing.hidden = !data.typing;
    });
    socket.on('presence', (data) => updateAvailability(Boolean(data?.available)));
    socket.on('disconnect', () => {
      if (conversation) {
        typing.hidden = true;
        customerTyping = false;
      }
      updateMessagePolling();
    });
  }

  function ensureSocketClient() {
    if (window.io) {
      connectSocket();
      return;
    }
    if (socketClientLoading || Date.now() < socketRetryAt) return;
    socketClientLoading = true;
    const script = document.createElement('script');
    script.src = 'https://cdn.socket.io/4.8.1/socket.io.min.js';
    script.integrity = 'sha384-mkQ3/7FUtcGyoppY6bz/PORYoGqOl7/aSUMn2ymDOJcapfS6PHqxhRTMh1RR0Q6+';
    script.crossOrigin = 'anonymous';
    script.onload = () => {
      socketClientLoading = false;
      if (!window.io) {
        socketRetryAt = Date.now() + 30000;
        socketUnavailable = true;
        updateAvailability(agentAvailable);
        updateMessagePolling();
        return;
      }
      socketUnavailable = false;
      updateAvailability(agentAvailable);
      connectSocket();
    };
    script.onerror = () => {
      socketClientLoading = false;
      socketRetryAt = Date.now() + 30000;
      socketUnavailable = true;
      updateAvailability(agentAvailable);
      updateMessagePolling();
    };
    document.head.append(script);
  }

  async function refreshPresence() {
    try {
      const data = await request('/support/presence');
      updateAvailability(Boolean(data.available));
    } catch {
      availability.textContent = 'Status unavailable';
    }
  }

  function updateAvailability(available) {
    agentAvailable = available;
    availability.textContent = socketUnavailable
      ? 'Chat will refresh automatically'
      : conversation?.status === 'assigned'
        ? 'Your support agent is here'
      : available
        ? 'We’re here to help you'
        : 'We’ll be right here';
    updateSupportStatus();
    if (!conversation || conversation.status !== 'assigned') {
      presenceIndicator.classList.toggle('is-available', available);
    }
  }

  function updateSupportStatus() {
    const assigned = conversation?.status === 'assigned';
    const online = assigned || agentAvailable;
    statusLabel.textContent = assigned ? 'Agent joined' : online ? 'Online' : 'Here to help';
    statusPill.classList.toggle('is-online', online);
  }

  function renderQuickReplies(replies) {
    quickReplies.replaceChildren();
    (replies || []).forEach((reply) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'fity-support-quick-reply';
      button.textContent = reply.label;
      button.addEventListener('click', () => {
        if (sendingMessage || button.disabled) return;
        if (reply.action === 'escalate') {
          requestCustomerCare(reply.priorCustomerMessageId || null);
        } else if (reply.action === 'resolve') {
          resolveConversation();
        } else if (reply.message) {
          sendCustomerMessage(reply.message, null, reply.selected_faq_id || null);
        }
      });
      quickReplies.append(button);
    });
    scrollArea.scrollTop = scrollArea.scrollHeight;
  }

  function latestAssistantMessageText() {
    return Array.from(
      messages.querySelectorAll('.fity-support-message-row:not(.is-customer) .fity-support-message p'),
    ).pop()?.textContent?.toLowerCase() || '';
  }

  function resumedQuickReplies() {
    const latestAssistantMessage = latestAssistantMessageText();
    if (
      conversation?.status === 'waiting'
      && !conversation.escalation_requested
      && (
        latestAssistantMessage.includes('does this look like the correct order')
        || latestAssistantMessage.includes('is this the correct order')
      )
    ) {
      return [
        { label: 'Yes, this is my order', message: 'yes', action: 'reply' },
        { label: 'No, this is not my order', message: 'no', action: 'reply' },
      ];
    }
    if (
      conversation?.status === 'waiting'
      && !conversation.escalation_requested
      && latestAssistantMessage.includes('are you satisfied with this order update')
    ) {
      return [
        { label: 'Connect me to customer care', action: 'escalate' },
        { label: 'I’m satisfied', action: 'resolve' },
      ];
    }
    if (latestAssistantMessage.includes('pick a topic below or type your question')) {
      return [
        { label: 'Products', message: 'I have a product question', action: 'reply' },
        { label: 'Orders', message: 'I need help with an order', action: 'reply' },
        { label: 'Payments', message: 'I have a payment question', action: 'reply' },
        { label: 'Delivery', message: 'I have a delivery question', action: 'reply' },
        { label: 'Returns', message: 'I need help with a return or refund', action: 'reply' },
      ];
    }
    if (
      conversation?.status === 'waiting'
      && !conversation.escalation_requested
      && (
        latestAssistantMessage.includes('connect you with customer care')
        || latestAssistantMessage.includes('would you like me to connect')
      )
    ) {
      return [{ label: 'Connect me to customer care', action: 'escalate' }];
    }
    if (
      latestAssistantMessage.includes('please enter your order reference')
      || latestAssistantMessage.includes('please enter your private tracking code')
    ) {
      return [];
    }
    return [];
  }

  function newMessageId() {
    if (window.crypto?.randomUUID) return window.crypto.randomUUID();
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  }

  async function openConversation(topic) {
    if (isAuthenticated) await ensureConversationRestored();
    if (conversation) {
      topics.hidden = true;
      prechat.hidden = true;
      thread.hidden = false;
      await refreshMessages();
      return;
    }
    clearError();
    if (!isAuthenticated) return;
    selectedTopic = topic;
    topics.hidden = true;
    prechat.hidden = false;
    thread.hidden = true;
    signInGate.hidden = true;
    prechatError.hidden = true;
    prechatError.textContent = '';
    topicPrompt.textContent = topicPrompts[topic]?.prompt || topicPrompts.general.prompt;
    suggestions.replaceChildren();
    (topicPrompts[topic]?.suggestions || topicPrompts.general.suggestions).forEach((suggestion) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'fity-support-suggestion';
      button.textContent = suggestion;
      button.addEventListener('click', () => {
        firstMessageInput.value = suggestion;
        firstMessageInput.focus();
      });
      suggestions.append(button);
    });
    firstNameInput.focus();
  }

  async function submitInitialMessage(event) {
    event.preventDefault();
    if (!isAuthenticated || !selectedTopic || !prechatForm.reportValidity()) return;
    const body = firstMessageInput.value.trim();
    const firstName = firstNameInput.value.trim();
    const lastName = lastNameInput.value.trim();
    if (!body || !firstName || !lastName) return;

    const submitButton = prechatForm.querySelector('button[type="submit"]');
    const draftKey = JSON.stringify([selectedTopic, firstName, lastName, body]);
    if (!pendingInitialMessage || pendingInitialMessage.draftKey !== draftKey) {
      pendingInitialMessage = { draftKey, id: newMessageId() };
    }
    submitButton.disabled = true;
    closeButton.disabled = true;
    prechatTyping.hidden = false;
    prechatError.hidden = true;
    try {
      const data = await request('/support/conversations', {
        method: 'POST',
        body: JSON.stringify({
          topic: selectedTopic,
          first_name: firstName,
          last_name: lastName,
          body,
          client_message_id: pendingInitialMessage.id,
        }),
      });
      const initialMessageId = pendingInitialMessage.id;
      conversation = data.conversation;
      updateConversation(conversation);
      ensureSocketClient();
      joinConversation();
      topics.hidden = true;
      signInGate.hidden = true;
      prechat.hidden = true;
      thread.hidden = false;
      messages.replaceChildren();
      scrollArea.scrollTop = 0;
      renderedIds.clear();
      cursor = 0;
      optimisticMessages.clear();
      appendMessage(data.message);
      appendMessage(data.bot_message);
      cursor = Math.max(data.message.id, data.bot_message.id);
      renderQuickReplies(data.quick_replies);
      updateMessagePolling();
      prechatForm.reset();
      pendingInitialMessage = null;
      if (data.connect_to_agent) await requestCustomerCare(initialMessageId);
    } catch (requestError) {
      prechatError.textContent = requestError.message;
      prechatError.hidden = false;
    } finally {
      prechatTyping.hidden = true;
      submitButton.disabled = false;
      closeButton.disabled = false;
    }
  }

  async function restoreConversation() {
    if (!isAuthenticated) return true;
    try {
      const data = await request('/support/conversations');
      if (!data.conversations?.length) return true;
      conversation = data.conversations[0];
      topics.hidden = true;
      thread.hidden = false;
      updateConversation(conversation);
      ensureSocketClient();
      joinConversation();
      await refreshMessages();
      if (!conversation.escalation_requested && conversation.status !== 'closed') {
        renderQuickReplies(resumedQuickReplies());
      }
      return true;
    } catch {
      availability.textContent = 'Saved chat history could not be checked. Please try again.';
      return false;
    }
  }

  function ensureConversationRestored() {
    if (!isAuthenticated || conversation || conversationRestoreComplete) {
      return Promise.resolve(true);
    }
    if (!conversationRestorePromise) {
      conversationRestorePromise = restoreConversation()
        .then((restored) => {
          if (restored) conversationRestoreComplete = true;
          return restored;
        })
        .finally(() => {
          conversationRestorePromise = null;
        });
    }
    return conversationRestorePromise;
  }

  async function sendCustomerMessage(body, file = null, selectedFaqId = null) {
    if (sendingMessage || !conversation || (!body && !file) || conversation.status === 'closed') return false;
    const originalFile = file;
    const fileKey = originalFile
      ? `${originalFile.name}:${originalFile.size}:${originalFile.lastModified}`
      : '';
    if (
      !pendingMessage
      || pendingMessage.body !== body
      || pendingMessage.fileKey !== fileKey
      || pendingMessage.selectedFaqId !== selectedFaqId
    ) {
      pendingMessage = { body, fileKey, selectedFaqId, id: newMessageId() };
    }
    const messageId = pendingMessage.id;
    sendingMessage = true;
    if (originalFile) uploading.hidden = false;
    closeButton.disabled = true;
    form.querySelector('button[type="submit"]').disabled = true;
    quickReplies.querySelectorAll('button').forEach((button) => { button.disabled = true; });
    botTyping.hidden = false;
    clearError();
    try {
      if (originalFile) {
        file = await window.FitySupportMedia?.compressImageForUpload(originalFile) || originalFile;
        if (file.size > 3 * 1024 * 1024) {
          throw new Error('Attachments must be 3 MB or smaller. Large photos are reduced automatically; try a smaller image if it still exceeds the limit.');
        }
      }
      appendOptimisticMessage(body || 'Shared an attachment.', messageId);
    } catch (requestError) {
      showError(requestError.message);
      sendingMessage = false;
      uploading.hidden = true;
      closeButton.disabled = false;
      form.querySelector('button[type="submit"]').disabled = false;
      quickReplies.querySelectorAll('button').forEach((button) => { button.disabled = false; });
      botTyping.hidden = true;
      return false;
    }
    try {
      const requestBody = file
        ? (() => {
          const formData = new FormData();
          formData.append('body', body);
          formData.append('client_message_id', messageId);
          if (selectedFaqId) formData.append('selected_faq_id', String(selectedFaqId));
          formData.append('attachment', file);
          return formData;
        })()
        : JSON.stringify({
          body,
          client_message_id: messageId,
          ...(selectedFaqId ? { selected_faq_id: selectedFaqId } : {}),
        });
      const data = await request(`/support/conversations/${encodeURIComponent(conversation.id)}/messages`, {
        method: 'POST',
        body: requestBody,
      });
      appendMessage(data.message);
      appendMessage(data.bot_message);
      if (data.conversation) updateConversation(data.conversation);
      if (data.bot_message) renderQuickReplies(data.quick_replies);
      if (textarea.value.trim() === body) {
        textarea.value = '';
        resizeComposer();
      }
      if (file) {
        fileInput.value = '';
        attachmentPreview.hidden = true;
        attachmentName.textContent = '';
      }
      pendingMessage = null;
      if (data.message.id) cursor = Math.max(cursor, data.message.id);
      if (data.bot_message?.id) cursor = Math.max(cursor, data.bot_message.id);
      clearTimeout(typingTimer);
      customerTyping = false;
      if (socket?.connected) socket.emit('typing', { conversation_id: conversation.id, typing: false, csrf_token: csrfToken });
      if (data.connect_to_agent) await requestCustomerCare(messageId);
      return true;
    } catch (requestError) {
      removeOptimisticMessage(messageId);
      showError(requestError.message);
      if (!textarea.value.trim()) {
        textarea.value = body;
        resizeComposer();
      }
      return false;
    } finally {
      sendingMessage = false;
      uploading.hidden = true;
      closeButton.disabled = false;
      botTyping.hidden = true;
      textarea.disabled = conversation?.status === 'closed';
      form.querySelector('button[type="submit"]').disabled = conversation?.status === 'closed';
      quickReplies.querySelectorAll('button').forEach((button) => { button.disabled = false; });
    }
  }

  async function requestCustomerCare(priorCustomerMessageId = null) {
    if (
      !conversation
      || conversation.status === 'closed'
      || customerCareRequestInProgress
    ) return;
    customerCareRequestInProgress = true;
    clearError();
    loaderMessage.textContent = 'Contacting customer care…';
    loader.hidden = false;
    quickReplies.replaceChildren();
    try {
      const data = await request(
        `/support/conversations/${encodeURIComponent(conversation.id)}/escalate`,
        {
          method: 'POST',
          ...(priorCustomerMessageId
            ? { body: JSON.stringify({ prior_customer_message_id: priorCustomerMessageId }) }
            : {}),
        },
      );
      appendMessage(data.customer_message);
      appendMessage(data.bot_message);
      cursor = Math.max(cursor, data.customer_message?.id || 0, data.bot_message?.id || 0);
      updateConversation(data.conversation);
    } catch (requestError) {
      stopQueueMessageRotation();
      loader.hidden = true;
      showError(requestError.message);
      renderQuickReplies(
        priorCustomerMessageId
          ? [{
            label: 'Retry connecting to customer care',
            action: 'escalate',
            priorCustomerMessageId,
          }]
          : resumedQuickReplies(),
      );
    } finally {
      customerCareRequestInProgress = false;
    }
  }

  async function resolveConversation() {
    if (!conversation || conversation.status === 'closed') return;
    clearError();
    try {
      const data = await request(
        `/support/conversations/${encodeURIComponent(conversation.id)}/resolve`,
        { method: 'POST' },
      );
      appendMessage(data.customer_message);
      appendMessage(data.bot_message);
      updateConversation(data.conversation);
      cursor = Math.max(cursor, data.customer_message.id, data.bot_message.id);
    } catch (requestError) {
      showError(requestError.message);
    }
  }

  async function submitConversationRating(event) {
    event.preventDefault();
    if (!conversation || conversation.status !== 'closed') return;
    const submit = ratingForm.querySelector('button[type="submit"]');
    submit.disabled = true;
    clearError();
    try {
      const formData = new FormData(ratingForm);
      const data = await request(
        `/support/conversations/${encodeURIComponent(conversation.id)}/rating`,
        {
          method: 'POST',
          body: JSON.stringify({
            rating: Number(formData.get('rating')),
            comment: String(formData.get('comment') || ''),
          }),
        },
      );
      updateConversation({ ...conversation, customer_rating: data.rating });
    } catch (requestError) {
      showError(requestError.message);
    } finally {
      submit.disabled = false;
    }
  }

  function resetConversationView() {
    stopReassurancePolling();
    reassuranceRequestInFlight = false;
    agentResponded = false;
    if (typingTimer) window.clearTimeout(typingTimer);
    if (customerTyping && socket?.connected && conversation) {
      socket.emit('typing', {
        conversation_id: conversation.id,
        typing: false,
        csrf_token: csrfToken,
      });
    }
    conversation = null;
    waitingSince = null;
    stopQueueMessageRotation();
    conversationRestoreComplete = true;
    selectedTopic = null;
    cursor = 0;
    pendingMessage = null;
    pendingInitialMessage = null;
    customerTyping = false;
    renderedIds.clear();
    optimisticMessages.clear();
    messages.replaceChildren();
    scrollArea.scrollTop = 0;
    quickReplies.replaceChildren();
    ratingForm.reset();
    ratingForm.hidden = true;
    ratingThanks.hidden = true;
    prechatForm.reset();
    fileInput.value = '';
    attachmentPreview.hidden = true;
    attachmentName.textContent = '';
    emojiPicker.hidden = true;
    emojiToggle.setAttribute('aria-expanded', 'false');
    loader.hidden = true;
    restartButton.hidden = true;
    thread.hidden = true;
    prechat.hidden = true;
    topics.hidden = !isAuthenticated;
    signInGate.hidden = isAuthenticated;
    downloadTranscript.disabled = true;
    clearError();
    updateMessagePolling();
  }

  async function leaveConversation() {
    if (closeButton.disabled) return;
    closeButton.disabled = true;
    clearError();
    try {
      if (isAuthenticated) {
        const restored = await ensureConversationRestored();
        if (!restored) {
          throw new Error('We could not confirm your active chat. Please try again.');
        }
      }
      if (conversation && conversation.status !== 'closed') {
        const data = await request(
          `/support/conversations/${encodeURIComponent(conversation.id)}/leave`,
          { method: 'POST' },
        );
        updateConversation(data.conversation);
      }
      resetConversationView();
      setOpen(false);
    } catch (requestError) {
      showError(requestError.message);
    } finally {
      closeButton.disabled = false;
    }
  }

  function sendMessage(event) {
    event.preventDefault();
    sendCustomerMessage(textarea.value.trim(), fileInput.files?.[0] || null);
  }

  function resizeComposer() {
    const maxHeight = 100;
    textarea.style.height = 'auto';
    textarea.style.height = `${Math.min(textarea.scrollHeight, maxHeight)}px`;
    textarea.style.overflowY = textarea.scrollHeight > maxHeight ? 'auto' : 'hidden';
  }

  async function downloadTranscriptFile() {
    if (!conversation) return;
    downloadTranscript.disabled = true;
    settingsStatus.textContent = 'Preparing your transcript…';
    settingsStatus.hidden = false;
    try {
      const response = await fetch(
        `/support/conversations/${encodeURIComponent(conversation.id)}/transcript`,
        { credentials: 'same-origin', cache: 'no-store' },
      );
      if (!response.ok) throw new Error('The transcript could not be downloaded. Please try again.');
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = `fitystores-chat-${conversation.id}.txt`;
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(objectUrl);
      settingsStatus.textContent = 'Your chat transcript has been downloaded.';
    } catch (requestError) {
      settingsStatus.textContent = requestError.message;
    } finally {
      downloadTranscript.disabled = !conversation;
    }
  }

  async function setNotificationsEnabled(enabled) {
    settingsStatus.hidden = true;
    if (!enabled) {
      notificationsEnabled = false;
      try { window.localStorage.setItem('fity-support-notifications', 'false'); } catch { /* Storage can be disabled. */ }
      notificationsToggle.checked = false;
      return;
    }
    if (!('Notification' in window)) {
      notificationsToggle.checked = false;
      settingsStatus.textContent = 'This browser does not support chat notifications.';
      settingsStatus.hidden = false;
      return;
    }
    let permission = Notification.permission;
    if (permission === 'default') permission = await Notification.requestPermission();
    if (permission !== 'granted') {
      notificationsToggle.checked = false;
      settingsStatus.textContent = permission === 'denied'
        ? 'Allow notifications in your browser settings to turn this on.'
        : 'Notifications were not enabled.';
      settingsStatus.hidden = false;
      return;
    }
    notificationsEnabled = true;
    try { window.localStorage.setItem('fity-support-notifications', 'true'); } catch { /* Storage can be disabled. */ }
    notificationsToggle.checked = true;
    settingsStatus.textContent = 'You’ll be notified when customer care replies while this page is in the background.';
    settingsStatus.hidden = false;
  }

  function initializeSettings() {
    try {
      notificationsEnabled = window.localStorage.getItem('fity-support-notifications') === 'true';
    } catch {
      notificationsEnabled = false;
    }
    notificationsToggle.checked = notificationsEnabled;
    if (notificationsEnabled && (!('Notification' in window) || Notification.permission !== 'granted')) {
      notificationsEnabled = false;
      notificationsToggle.checked = false;
    }
  }

  launcher.addEventListener('click', () => setOpen(panel.hidden));
  root.querySelector('[data-support-minimize]').addEventListener('click', () => setOpen(false));
  settingsToggle.addEventListener('click', () => {
    settingsMenu.hidden = !settingsMenu.hidden;
    settingsToggle.setAttribute('aria-expanded', String(!settingsMenu.hidden));
  });
  downloadTranscript.addEventListener('click', downloadTranscriptFile);
  maximizeButton.addEventListener('click', () => {
    const maximized = panel.classList.toggle('is-maximized');
    maximizeButton.textContent = maximized ? 'Restore window' : 'Maximize window';
    maximizeButton.setAttribute('aria-pressed', String(maximized));
  });
  notificationsToggle.addEventListener('change', () => {
    setNotificationsEnabled(notificationsToggle.checked).catch(() => {
      notificationsToggle.checked = false;
      notificationsEnabled = false;
      settingsStatus.textContent = 'Notifications could not be enabled. Check your browser settings.';
      settingsStatus.hidden = false;
    });
  });
  fileInput.addEventListener('change', () => {
    const file = fileInput.files?.[0];
    if (!file) {
      attachmentPreview.hidden = true;
      attachmentName.textContent = '';
      uploading.hidden = true;
      return;
    }
    const isImage = isImageAttachment(file);
    if (file.size > 3 * 1024 * 1024 && !isImage) {
      fileInput.value = '';
      attachmentPreview.hidden = true;
      showError('Attachments must be 3 MB or smaller.');
      return;
    }
    clearError();
    const imageHint = isImage && file.size >= 350 * 1024
      ? ' · reduced before sending'
      : '';
    attachmentName.textContent = `${file.name} · ${(file.size / 1024 / 1024).toFixed(2)} MB${imageHint}`;
    attachmentPreview.hidden = false;
    textarea.focus();
  });
  removeAttachment.addEventListener('click', () => {
    fileInput.value = '';
    attachmentPreview.hidden = true;
    attachmentName.textContent = '';
    uploading.hidden = true;
    fileInput.focus();
  });
  root.querySelectorAll('[data-support-topic]').forEach((button) => {
    button.addEventListener('click', () => openConversation(button.dataset.supportTopic));
  });
  root.querySelector('[data-support-back]').addEventListener('click', () => {
    prechat.hidden = true;
    topics.hidden = false;
    prechatError.hidden = true;
    selectedTopic = null;
    pendingInitialMessage = null;
  });
  prechatForm.addEventListener('submit', submitInitialMessage);
  form.addEventListener('submit', sendMessage);
  ratingForm.addEventListener('submit', submitConversationRating);

  textarea.addEventListener('input', () => {
    resizeComposer();
    if (!socket?.connected || !conversation) return;
    if (!customerTyping) {
      customerTyping = true;
      socket.emit('typing', { conversation_id: conversation.id, typing: true, csrf_token: csrfToken });
    }
    clearTimeout(typingTimer);
    typingTimer = setTimeout(() => {
      customerTyping = false;
      if (conversation) socket.emit('typing', { conversation_id: conversation.id, typing: false, csrf_token: csrfToken });
    }, 1400);
  });
  resizeComposer();

  closeButton.addEventListener('click', () => {
    if (conversation && conversation.status !== 'closed') {
      closeConfirm.showModal();
      confirmCancelButton.focus();
      return;
    }
    leaveConversation();
  });
  confirmCancelButton.addEventListener('click', () => {
    closeConfirm.close();
    closeButton.focus();
  });
  confirmLeaveButton.addEventListener('click', () => {
    closeConfirm.close();
    leaveConversation();
  });
  restartButton.addEventListener('click', resetConversationView);
  emojiToggle.addEventListener('click', () => {
    emojiPicker.hidden = !emojiPicker.hidden;
    emojiToggle.setAttribute('aria-expanded', String(!emojiPicker.hidden));
    if (!emojiPicker.hidden) {
      emojiPicker.querySelector('button')?.focus();
    }
  });
  emojiPicker.addEventListener('click', (event) => {
    const choice = event.target.closest('[data-support-emoji]');
    if (!choice || textarea.disabled) return;
    const start = textarea.selectionStart;
    const end = textarea.selectionEnd;
    textarea.setRangeText(choice.dataset.supportEmoji, start, end, 'end');
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
    textarea.focus();
    emojiPicker.hidden = true;
    emojiToggle.setAttribute('aria-expanded', 'false');
  });
  agentAvatar.addEventListener('error', () => {
    if (agentAvatar.src !== new URL(fallbackAvatar, window.location.href).href) {
      agentAvatar.src = fallbackAvatar;
    }
  }, { once: true });

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !panel.hidden) {
      if (closeConfirm.open) {
        return;
      } else if (!emojiPicker.hidden) {
        emojiPicker.hidden = true;
        emojiToggle.setAttribute('aria-expanded', 'false');
        emojiToggle.focus();
      } else if (!settingsMenu.hidden) {
        settingsMenu.hidden = true;
        settingsToggle.setAttribute('aria-expanded', 'false');
        settingsToggle.focus();
      } else {
        setOpen(false);
      }
    }
  });
  document.addEventListener('click', (event) => {
    if (!settingsMenu.hidden && !event.target.closest('.fity-support-header')) {
      settingsMenu.hidden = true;
      settingsToggle.setAttribute('aria-expanded', 'false');
    }
  });

  window.setInterval(() => {
    if (!panel.hidden) refreshPresence();
  }, 30000);
  avoidCookieNoticeOverlap();
  initializeSettings();
  if (new URLSearchParams(window.location.search).get('support_chat') === '1') {
    setOpen(true);
    if (isAuthenticated) topics.hidden = false;
  }
})();
