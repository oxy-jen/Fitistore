(() => {
  const root = document.querySelector('[data-support-admin]');
  if (!root) return;

  const list = root.querySelector('[data-support-admin-conversations]');
  const searchInput = root.querySelector('[data-support-admin-search]');
  const sortSelect = root.querySelector('[data-support-admin-sort]');
  const countLabel = root.querySelector('[data-support-admin-count]');
  const filterButtons = [...root.querySelectorAll('[data-support-admin-filter]')];
  const empty = root.querySelector('[data-support-admin-empty]');
  const active = root.querySelector('[data-support-admin-active]');
  const messages = root.querySelector('[data-support-admin-messages]');
  const compose = root.querySelector('[data-support-admin-compose]');
  const textarea = compose.querySelector('textarea');
  const claimButton = root.querySelector('[data-support-admin-claim]');
  const closeButton = root.querySelector('[data-support-admin-close]');
  const title = root.querySelector('[data-support-admin-title]');
  const topic = root.querySelector('[data-support-admin-topic]');
  const status = root.querySelector('[data-support-admin-status]');
  const typing = root.querySelector('[data-support-admin-typing]');
  const notice = document.querySelector('[data-support-admin-notice]');
  const availability = document.querySelector('[data-support-agent-status]');
  const refreshButton = document.querySelector('[data-support-admin-refresh]');
  const claimBanner = root.querySelector('[data-support-admin-claim-banner]');
  const transferBanner = root.querySelector('[data-support-admin-transfer-banner]');
  const transferLabel = root.querySelector('[data-support-admin-transfer-label]');
  const transferMeta = root.querySelector('[data-support-admin-transfer-meta]');
  const fileInput = root.querySelector('[data-support-admin-file]');
  const attachmentPreview = root.querySelector('[data-support-admin-attachment-preview]');
  const attachmentName = root.querySelector('[data-support-admin-attachment-name]');
  const uploading = root.querySelector('[data-support-admin-uploading]');
  const removeAttachment = root.querySelector('[data-support-admin-remove-attachment]');
  const avatar = root.querySelector('[data-support-admin-avatar]');
  const emailLabel = root.querySelector('[data-support-admin-email]');
  const liveDot = root.querySelector('[data-support-admin-live-dot]');
  const detailsPanel = root.querySelector('[data-support-admin-details]');
  const detailsToggle = root.querySelector('[data-support-admin-details-toggle]');
  const notificationsToggle = root.querySelector('[data-support-admin-notifications]');
  const menuToggle = root.querySelector('[data-support-admin-menu-toggle]');
  const moreMenu = root.querySelector('[data-support-admin-more-menu]');
  const transferControl = root.querySelector('[data-support-admin-transfer-control]');
  const transferAgent = root.querySelector('[data-support-admin-transfer-agent]');
  const transferButton = root.querySelector('[data-support-admin-transfer]');
  const notesPanel = root.querySelector('[data-support-admin-notes]');
  const noteList = root.querySelector('[data-support-admin-note-list]');
  const noteForm = root.querySelector('[data-support-admin-note-form]');
  const noteTextarea = noteForm.querySelector('textarea');
  const profileDialog = document.querySelector('[data-support-profile-dialog]');
  const profileOpenButton = document.querySelector('[data-support-profile-open]');
  const profileForm = profileDialog?.querySelector('[data-support-profile-form]');
  const profileName = profileDialog?.querySelector('[data-support-profile-name]');
  const profileBio = profileDialog?.querySelector('[data-support-profile-bio]');
  const profileEmail = profileDialog?.querySelector('[data-support-profile-email]');
  const profileImage = profileDialog?.querySelector('[data-support-profile-image]');
  const supportAgentRole = root.dataset.supportAdminRole === 'support_agent';
  const downloadButton = root.querySelector('[data-support-admin-download]');
  const copyLinkButton = root.querySelector('[data-support-admin-copy-link]');
  const emojiToggle = root.querySelector('[data-support-admin-emoji-toggle]');
  const emojiPicker = root.querySelector('[data-support-admin-emoji-picker]');
  const detailsClose = root.querySelector('[data-support-admin-details-close]');
  const mobileBack = root.querySelector('[data-support-admin-mobile-back]');
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const adminId = Number(root.dataset.supportAdminId);
  const topicNames = {
    general: 'General help',
    orders: 'Orders',
    payments: 'Payments',
    delivery: 'Delivery and collection',
    returns: 'Returns',
    products: 'Products',
  };

  let conversations = [];
  let selected = null;
  let cursor = 0;
  let socket = null;
  let socketClientLoading = false;
  let socketRetryAt = 0;
  let messageTimer = null;
  let listRefreshTimer = null;
  let presenceUpdateRunning = false;
  let queuedPresenceStatus = null;
  let agentLeaving = false;
  let typingTimer = null;
  let loadingConversationId = null;
  let agentTyping = false;
  let pendingMessage = null;
  let selectedFilter = 'all';
  let notificationsEnabled = false;
  const renderedIds = new Set();
  const notifiedMessageIds = new Set();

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
        ? 'Your admin session expired. Sign in again to continue.'
        : 'Support inbox returned an unexpected response. Please try again.');
    }
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Support inbox could not be reached. Please try again.');
    return data;
  }

  function showNotice(message) {
    notice.textContent = message;
    notice.hidden = false;
  }

  function isImageAttachment(file) {
    return file.type.startsWith('image/') || /\.(jpe?g|png|webp)$/i.test(file.name);
  }

  function clearNotice() {
    notice.textContent = '';
    notice.hidden = true;
  }

  function messageId() {
    if (window.crypto?.randomUUID) return window.crypto.randomUUID();
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  }

  function appendMessage(message) {
    if (!message || renderedIds.has(message.id)) return;
    renderedIds.add(message.id);
    const article = document.createElement('article');
    article.className = `support-admin-message${message.sender_type === 'agent' ? ' is-agent' : ''}`;
    const sender = document.createElement('strong');
    sender.textContent = message.sender_name || (message.sender_type === 'agent' ? 'Agent' : 'Customer');
    const body = document.createElement('p');
    body.textContent = message.body;
    const time = document.createElement('time');
    const date = new Date(message.created_at);
    time.dateTime = Number.isNaN(date.getTime()) ? '' : date.toISOString();
    time.textContent = Number.isNaN(date.getTime())
      ? ''
      : date.toLocaleString([], { dateStyle: 'short', timeStyle: 'short' });
    article.append(sender, body);
    if (message.attachment?.url) {
      let attachment = window.FitySupportMedia?.createAttachment(
        message.attachment,
        'support-admin-message-attachment',
      );
      if (!attachment) {
        attachment = document.createElement('a');
        attachment.className = 'support-admin-message-attachment';
        attachment.href = message.attachment.url;
        attachment.textContent = `📎 ${message.attachment.filename}`;
      }
      article.append(attachment);
    }
    article.append(time);
    messages.append(article);
    messages.scrollTop = messages.scrollHeight;
  }

  function initials(name) {
    return String(name || 'Customer')
      .trim()
      .split(/\s+/)
      .slice(0, 2)
      .map((part) => part.charAt(0).toUpperCase())
      .join('') || 'C';
  }

  function relativeTime(value) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    const seconds = Math.max(0, Math.floor((Date.now() - date.getTime()) / 1000));
    if (seconds < 60) return 'now';
    if (seconds < 3600) return `${Math.floor(seconds / 60)}m`;
    if (seconds < 86400) return `${Math.floor(seconds / 3600)}h`;
    if (seconds < 604800) return `${Math.floor(seconds / 86400)}d`;
    return date.toLocaleDateString([], { month: 'short', day: 'numeric' });
  }

  function statusLabel(conversation) {
    if (conversation.status === 'closed') return 'Closed';
    if (conversation.status === 'assigned') return `Assigned to ${conversation.assigned || 'an agent'}`;
    if (conversation.escalation_requested) return 'Needs agent';
    return 'Self-service';
  }

  function filteredConversations() {
    const query = searchInput.value.trim().toLocaleLowerCase();
    const filtered = conversations.filter((conversation) => {
      if (selectedFilter === 'needs-agent'
          && !(conversation.status === 'waiting' && conversation.escalation_requested)) return false;
      if (selectedFilter === 'assigned' && conversation.status !== 'assigned') return false;
      if (selectedFilter === 'self-service'
          && !(conversation.status === 'waiting' && !conversation.escalation_requested)) return false;
      if (selectedFilter === 'closed' && conversation.status !== 'closed') return false;
      if (!query) return true;
      const lastMessage = conversation.last_message?.body || '';
      return [
        conversation.customer_name,
        conversation.customer_email,
        topicNames[conversation.topic],
        lastMessage,
      ].some((value) => String(value || '').toLocaleLowerCase().includes(query));
    });
    const direction = sortSelect.value === 'oldest' ? 1 : -1;
    return filtered.sort((left, right) => {
      const leftWaiting = left.status === 'waiting' && left.escalation_requested;
      const rightWaiting = right.status === 'waiting' && right.escalation_requested;
      if (leftWaiting !== rightWaiting) return leftWaiting ? -1 : 1;
      if (leftWaiting && rightWaiting) {
        return new Date(left.escalation_requested_at || left.created_at).getTime()
          - new Date(right.escalation_requested_at || right.created_at).getTime();
      }
      return direction * (
        new Date(left.last_message_at || left.created_at).getTime()
        - new Date(right.last_message_at || right.created_at).getTime()
      );
    });
  }

  function updateFilterCounts() {
    const counts = {
      all: conversations.length,
      'needs-agent': conversations.filter((item) => item.status === 'waiting' && item.escalation_requested).length,
      assigned: conversations.filter((item) => item.status === 'assigned').length,
      'self-service': conversations.filter((item) => item.status === 'waiting' && !item.escalation_requested).length,
      closed: conversations.filter((item) => item.status === 'closed').length,
    };
    Object.entries(counts).forEach(([key, count]) => {
      const counter = root.querySelector(`[data-support-admin-filter-count="${key}"]`);
      if (counter) counter.textContent = String(count);
    });
  }

  function updateSelected(conversation) {
    if (!conversation) return;
    if (selected?.id === conversation.id) conversation = { ...selected, ...conversation };
    selected = conversation;
    topic.textContent = topicNames[conversation.topic] || 'General help';
    const customerName = conversation.customer_name || conversation.customer_email || 'Customer conversation';
    const customerEmail = conversation.customer_email || '';
    title.textContent = customerName;
    emailLabel.textContent = customerEmail || 'Email unavailable';
    avatar.textContent = initials(customerName);
    root.querySelector('[data-support-admin-details-avatar]').textContent = initials(customerName);
    root.querySelector('[data-support-admin-details-name]').textContent = customerName;
    const detailsEmail = root.querySelector('[data-support-admin-details-email]');
    detailsEmail.textContent = customerEmail || 'Email unavailable';
    if (customerEmail) detailsEmail.href = `mailto:${customerEmail}`;
    else detailsEmail.removeAttribute('href');
    const assignedToMe = Number(conversation.assigned_admin_id) === adminId;
    const isManager = root.dataset.supportAdminRole !== 'support_agent';
    const isWaiting = conversation.status === 'waiting' && conversation.escalation_requested;
    status.textContent = conversation.status === 'assigned'
      ? `Assigned to ${conversation.assigned || 'an agent'}`
      : conversation.status === 'closed'
        ? 'Closed'
        : conversation.escalation_requested
          ? 'Waiting for an agent'
          : 'Customer is using self-service';
    claimBanner.hidden = !isWaiting;
    const transfer = conversation.transfer;
    const isTransferredToMe = (
      transfer
      && Number(transfer.target_admin_id) === adminId
      && conversation.status === 'assigned'
    );
    transferBanner.hidden = !isTransferredToMe;
    if (isTransferredToMe) {
      transferLabel.textContent = `Transferred to you · ${transfer.topic_label || topicNames[conversation.topic] || 'General help'}`;
      transferMeta.textContent = transfer.actor_name
        ? `From ${transfer.actor_name}`
        : 'Transfer context';
    } else {
      transferLabel.textContent = 'Transferred to you';
      transferMeta.textContent = '';
    }
    closeButton.hidden = (!assignedToMe && !isManager) || conversation.status === 'closed';
    compose.hidden = (!assignedToMe && !isManager) || conversation.status === 'closed';
    const canViewNotes = assignedToMe || isManager || isWaiting;
    notesPanel.hidden = !conversation.escalation_requested || !canViewNotes;
    if (notesPanel.hidden) renderInternalNotes([]);
    transferControl.hidden = (
      !conversation.escalation_requested
      || conversation.status === 'closed'
      || (!assignedToMe && !isManager)
    );
    liveDot.classList.toggle('is-online', conversation.status === 'assigned');
    liveDot.classList.toggle('is-closed', conversation.status === 'closed');
    detailsToggle.disabled = false;
    root.querySelector('[data-support-admin-details-topic]').textContent = topicNames[conversation.topic] || 'General help';
    root.querySelector('[data-support-admin-details-status]').textContent = statusLabel(conversation);
    root.querySelector('[data-support-admin-details-assigned]').textContent = conversation.assigned || 'Unassigned';
    const created = new Date(conversation.created_at);
    root.querySelector('[data-support-admin-details-created]').textContent = Number.isNaN(created.getTime())
      ? '—'
      : created.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
    root.querySelector('[data-support-admin-details-notification]').textContent = conversation.notification_status || 'Not recorded';
    fileInput.disabled = compose.hidden;
    if (compose.hidden) {
      attachmentPreview.hidden = true;
      attachmentName.textContent = '';
      fileInput.value = '';
    }
  }

  function renderConversationList() {
    list.replaceChildren();
    updateFilterCounts();
    const visibleConversations = filteredConversations();
    countLabel.textContent = `${visibleConversations.length} of ${conversations.length} conversations`;
    if (!visibleConversations.length) {
      const message = document.createElement('p');
      message.className = 'support-admin-empty-list';
      message.textContent = conversations.length
        ? 'No conversations match this search or filter.'
        : 'No open conversations right now.';
      list.append(message);
      return;
    }

    visibleConversations.forEach((conversation) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'support-admin-conversation-row';
      button.setAttribute('aria-current', String(selected?.id === conversation.id));
      const conversationAvatar = document.createElement('span');
      conversationAvatar.className = 'support-admin-row-avatar';
      const palette = ['is-coral', 'is-violet', 'is-teal', 'is-gold'];
      conversationAvatar.classList.add(palette[(conversation.id.length + conversation.id.charCodeAt(0)) % palette.length]);
      conversationAvatar.textContent = initials(conversation.customer_name || conversation.customer_email);
      if (conversation.status === 'assigned') {
        const online = document.createElement('i');
        online.setAttribute('aria-hidden', 'true');
        conversationAvatar.append(online);
      }
      const heading = document.createElement('div');
      heading.className = 'support-admin-row-heading';
      const name = document.createElement('strong');
      name.textContent = conversation.customer_name || 'Customer';
      const time = document.createElement('time');
      time.textContent = relativeTime(conversation.last_message_at || conversation.created_at);
      heading.append(name, time);
      const email = document.createElement('span');
      email.className = 'support-admin-row-email';
      email.textContent = conversation.customer_email || 'Email unavailable';
      email.title = conversation.customer_email || 'Email unavailable';
      const excerpt = document.createElement('span');
      excerpt.className = 'support-admin-row-preview';
      excerpt.textContent = conversation.last_message?.body || 'No messages yet';
      if (conversation.last_message?.attachment) {
        excerpt.textContent = `Attachment · ${conversation.last_message.attachment.filename}`;
      }
      const details = document.createElement('div');
      details.className = 'support-admin-row-meta';
      const topicName = topicNames[conversation.topic] || 'General help';
      const topicBadge = document.createElement('span');
      topicBadge.textContent = topicName;
      const state = document.createElement('span');
      state.className = 'support-admin-row-state';
      const isTransferredToMe = (
        conversation.transfer
        && Number(conversation.transfer.target_admin_id) === adminId
        && conversation.status === 'assigned'
      );
      if (isTransferredToMe) {
        state.classList.add('is-assigned');
        state.textContent = `Transferred to you · ${topicName}`;
      } else if (conversation.escalation_requested && conversation.status === 'waiting') {
        state.classList.add('is-needs-agent');
      } else if (conversation.status === 'assigned') {
        state.classList.add('is-assigned');
      }
      if (!isTransferredToMe) state.textContent = statusLabel(conversation);
      details.append(topicBadge, document.createTextNode('·'), state);
      button.append(conversationAvatar, heading, email, excerpt, details);
      button.addEventListener('click', () => selectConversation(conversation));
      list.append(button);
    });
  }

  function scheduleListRefresh() {
    if (listRefreshTimer) window.clearTimeout(listRefreshTimer);
    listRefreshTimer = window.setTimeout(() => {
      listRefreshTimer = null;
      refreshList();
    }, 120);
  }

  function applyQueueUpdate(data) {
    if (data?.last_message?.sender_type === 'customer') {
      showCustomerNotification(data.last_message);
    }
    if (!data?.conversation_id || !data.last_message) {
      scheduleListRefresh();
      return;
    }
    const index = conversations.findIndex((item) => item.id === data.conversation_id);
    if (index < 0) {
      scheduleListRefresh();
      return;
    }
    const updated = {
      ...conversations[index],
      status: data.status || conversations[index].status,
      escalation_requested: typeof data.escalation_requested === 'boolean'
        ? data.escalation_requested
        : conversations[index].escalation_requested,
      last_message: data.last_message,
      last_message_at: data.last_message.created_at || conversations[index].last_message_at,
    };
    conversations[index] = updated;
    if (selected?.id === updated.id) selected = { ...selected, ...updated };
    renderConversationList();
  }

  async function refreshList() {
    try {
      const data = await request('/admin/support/api/conversations');
      conversations = data.conversations || [];
      if (selected) {
        const updated = conversations.find((item) => item.id === selected.id);
        if (updated) updateSelected(updated);
      }
      renderConversationList();
      if (
        supportAgentRole
        && !new URLSearchParams(window.location.search).get('conversation')
        && (!selected || selected.status === 'closed')
      ) {
        const assignedToMe = conversations.find((item) => (
          item.status === 'assigned' && Number(item.assigned_admin_id) === adminId
        ));
        if (assignedToMe) selectConversation(assignedToMe);
      }
    } catch (requestError) {
      showNotice(requestError.message);
    }
  }

  async function refreshMessages() {
    const conversation = selected;
    if (!conversation || loadingConversationId === conversation.id) return;
    loadingConversationId = conversation.id;
    try {
      const data = await request(`/admin/support/api/conversations/${encodeURIComponent(conversation.id)}/messages?after=${cursor}`);
      if (selected?.id !== conversation.id) return;
      updateSelected(data.conversation);
      data.messages.forEach(appendMessage);
      if (data.messages.length) cursor = Math.max(cursor, ...data.messages.map((message) => message.id));
    } catch (requestError) {
      if (selected?.id === conversation.id) showNotice(requestError.message);
    } finally {
      if (loadingConversationId === conversation.id) loadingConversationId = null;
    }
  }

  function updateMessagePolling() {
    if (messageTimer) window.clearInterval(messageTimer);
    messageTimer = null;
    if (!selected || socket?.connected) return;
    messageTimer = window.setInterval(() => {
      if (selected && !socket?.connected) refreshMessages();
    }, 1000);
  }

  function joinSelectedConversation() {
    if (!socket?.connected || !selected) return;
    socket.emit('join_conversation', {
      conversation_id: selected.id,
      csrf_token: csrfToken,
    });
  }

  async function sendHeartbeat(status = availability.value) {
    queuedPresenceStatus = status;
    if (presenceUpdateRunning || agentLeaving) return;
    presenceUpdateRunning = true;
    try {
      while (queuedPresenceStatus && !agentLeaving) {
        const requestedStatus = queuedPresenceStatus;
        queuedPresenceStatus = null;
        const data = await request('/admin/support/api/agent/presence', {
          method: 'POST',
          body: JSON.stringify({ status: requestedStatus }),
        });
        availability.value = data.status;
        if (data.assigned_conversation) {
          await selectConversation(data.assigned_conversation);
        }
        if (data.message) showNotice(data.message);
        else clearNotice();
      }
    } catch (requestError) {
      showNotice(requestError.message);
    } finally {
      presenceUpdateRunning = false;
    }
  }

  function markAgentAway() {
    if (!supportAgentRole || agentLeaving) return;
    agentLeaving = true;
    queuedPresenceStatus = null;
    const payload = new URLSearchParams({
      csrf_token: csrfToken,
      status: 'away',
      release_active: 'true',
    });
    if (!navigator.sendBeacon('/admin/support/api/agent/presence', payload)) {
      fetch('/admin/support/api/agent/presence', {
        method: 'POST',
        credentials: 'same-origin',
        keepalive: true,
        headers: {
          'Content-Type': 'application/x-www-form-urlencoded',
          'X-CSRFToken': csrfToken,
        },
        body: payload.toString(),
      }).catch(() => {});
    }
  }

  function connectSocket() {
    if (!window.io || socket) return;
    socket = window.io('/support', {
      transports: ['polling', 'websocket'],
      reconnection: true,
      timeout: 8000,
    });
    socket.on('connect', () => {
      socket.emit('join_support_queue', { csrf_token: csrfToken });
      joinSelectedConversation();
      refreshList();
      if (selected) refreshMessages();
      updateMessagePolling();
    });
    socket.on('queue_update', applyQueueUpdate);
    socket.on('message', (message) => {
      if (selected?.id === message?.conversation_id) {
        const isNewMessage = !renderedIds.has(message.id);
        appendMessage(message);
        if (isNewMessage) showCustomerNotification(message);
      }
    });
    socket.on('typing', (data) => {
      if (data?.conversation_id === selected?.id && data.sender_type === 'customer') typing.hidden = !data.typing;
    });
    socket.on('closed', (data) => {
      if (data?.conversation?.id === selected?.id) updateSelected(data.conversation);
      scheduleListRefresh();
    });
    socket.on('disconnect', () => {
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
        updateMessagePolling();
        return;
      }
      connectSocket();
    };
    script.onerror = () => {
      socketClientLoading = false;
      socketRetryAt = Date.now() + 30000;
      updateMessagePolling();
    };
    document.head.append(script);
  }

  async function selectConversation(conversation) {
    clearNotice();
    moreMenu.hidden = true;
    emojiPicker.hidden = true;
    menuToggle.setAttribute('aria-expanded', 'false');
    emojiToggle.setAttribute('aria-expanded', 'false');
    notesPanel.open = false;
    selected = conversation;
    root.classList.add('is-chat-open');
    cursor = 0;
    renderedIds.clear();
    messages.replaceChildren();
    renderInternalNotes([]);
    empty.hidden = true;
    active.hidden = false;
    updateSelected(conversation);
    renderConversationList();
    connectSocket();
    joinSelectedConversation();
    await Promise.all([
      refreshMessages(),
      loadInternalNotes(),
      loadTransferAgents(),
    ]);
    updateMessagePolling();
  }

  function renderInternalNotes(notes) {
    noteList.replaceChildren();
    if (!notes.length) {
      const emptyNote = document.createElement('p');
      emptyNote.className = 'support-admin-note-empty';
      emptyNote.textContent = 'No private notes yet.';
      noteList.append(emptyNote);
      return;
    }
    notes.forEach((note) => {
      const article = document.createElement('article');
      article.className = 'support-admin-internal-note';
      const author = document.createElement('strong');
      author.textContent = `${note.author_name} · ${new Date(note.created_at).toLocaleString()}`;
      const body = document.createElement('p');
      body.textContent = note.body;
      article.append(author, body);
      noteList.append(article);
    });
  }

  async function loadInternalNotes() {
    if (!selected?.escalation_requested) {
      renderInternalNotes([]);
      return;
    }
    const conversationId = selected.id;
    try {
      const data = await request(
        `/admin/support/api/conversations/${encodeURIComponent(conversationId)}/internal-notes`,
      );
      if (selected?.id === conversationId) renderInternalNotes(data.notes || []);
    } catch (requestError) {
      showNotice(requestError.message);
    }
  }

  async function loadTransferAgents() {
    transferAgent.replaceChildren();
    transferButton.disabled = true;
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = 'Choose a teammate or admin';
    transferAgent.append(placeholder);
    if (!selected?.escalation_requested || selected.status === 'closed') return;
    const conversationId = selected.id;
    try {
      const data = await request('/admin/support/api/agents/available');
      if (selected?.id !== conversationId) return;
      (data.agents || []).forEach((agent) => {
        const option = document.createElement('option');
        option.value = agent.id;
        const role = agent.role === 'support_agent' ? 'Support agent' : 'Admin';
        const status = agent.availability || 'offline';
        option.textContent = `${agent.name} (${role}, ${status})`;
        transferAgent.append(option);
      });
      transferButton.disabled = transferAgent.options.length <= 1;
    } catch (requestError) {
      showNotice(requestError.message);
    }
  }

  async function transferConversation() {
    if (!selected || !transferAgent.value) {
      showNotice('Choose a teammate or admin to receive this conversation.');
      return;
    }
    transferButton.disabled = true;
    try {
      const data = await request(
        `/admin/support/api/conversations/${encodeURIComponent(selected.id)}/transfer`,
        { method: 'POST', body: JSON.stringify({ agent_id: transferAgent.value }) },
      );
      updateSelected(data.conversation);
      availability.value = data.agent_status || availability.value;
      await refreshList();
      if (data.next_conversation) await selectConversation(data.next_conversation);
      await loadTransferAgents();
    } catch (requestError) {
      showNotice(requestError.message);
      await loadTransferAgents();
    } finally {
      transferButton.disabled = false;
    }
  }

  async function addInternalNote(event) {
    event.preventDefault();
    if (!selected) return;
    const body = noteTextarea.value.trim();
    if (!body) return;
    const submit = noteForm.querySelector('button[type="submit"]');
    submit.disabled = true;
    try {
      await request(
        `/admin/support/api/conversations/${encodeURIComponent(selected.id)}/internal-notes`,
        { method: 'POST', body: JSON.stringify({ body }) },
      );
      noteTextarea.value = '';
      await loadInternalNotes();
    } catch (requestError) {
      showNotice(requestError.message);
    } finally {
      submit.disabled = false;
    }
  }

  async function loadProfile() {
    if (!profileName || !profileBio || !profileEmail) {
      showNotice('Profile settings are unavailable. Refresh the page and try again.');
      return;
    }
    try {
      const data = await request('/admin/support/api/agent/profile');
      profileName.value = data.display_name || '';
      profileBio.value = data.biography || '';
      profileEmail.textContent = data.email || data.username;
    } catch (requestError) {
      showNotice(requestError.message);
    }
  }

  async function saveProfile(event) {
    event.preventDefault();
    if (!profileName || !profileBio) {
      showNotice('Profile settings are unavailable. Refresh the page and try again.');
      return;
    }
    const payload = { biography: profileBio.value };
    if (!supportAgentRole) payload.display_name = profileName.value;
    try {
      const data = await request('/admin/support/api/agent/profile', {
        method: 'PATCH',
        body: JSON.stringify(payload),
      });
      profileName.value = data.display_name || profileName.value;
      profileBio.value = data.biography || '';
      showNotice('Your profile was saved.');
    } catch (requestError) {
      showNotice(requestError.message);
    }
  }

  async function requestNameChange() {
    const requestedName = profileDialog?.querySelector('[data-support-name-request-value]');
    if (!requestedName?.value.trim()) {
      showNotice('Enter the display name you would like to request.');
      return;
    }
    try {
      await request('/admin/support/api/agent/name-change-requests', {
        method: 'POST',
        body: JSON.stringify({ requested_name: requestedName.value }),
      });
      requestedName.value = '';
      showNotice('Your display-name request was sent for approval.');
    } catch (requestError) {
      showNotice(requestError.message);
    }
  }

  async function uploadProfileImage() {
    if (!profileImage) {
      showNotice('Profile image upload is unavailable. Refresh the page and try again.');
      return;
    }
    const file = profileImage.files?.[0];
    if (!file) {
      showNotice('Choose a JPEG, PNG, or WEBP image first.');
      return;
    }
    const formData = new FormData();
    formData.append('image', file);
    try {
      const result = await request('/admin/support/api/agent/profile-image', {
        method: 'POST',
        body: formData,
      });
      const profileAvatar = root.querySelector('[data-support-admin-profile-avatar]');
      if (profileAvatar && result.profile_image_url) {
        const image = document.createElement('img');
        image.src = result.profile_image_url;
        image.alt = '';
        profileAvatar.replaceChildren(image);
      }
      profileImage.value = '';
      showNotice('Your profile image was updated.');
    } catch (requestError) {
      showNotice(requestError.message);
    }
  }

  async function changePassword() {
    const currentPassword = profileDialog?.querySelector('[data-support-current-password]');
    const newPassword = profileDialog?.querySelector('[data-support-new-password]');
    const confirmation = profileDialog?.querySelector('[data-support-password-confirmation]');
    if (!currentPassword || !newPassword || !confirmation) {
      showNotice('Password controls are unavailable. Refresh the page and try again.');
      return;
    }
    try {
      await request('/admin/support/api/agent/password', {
        method: 'POST',
        body: JSON.stringify({
          current_password: currentPassword.value,
          new_password: newPassword.value,
          password_confirmation: confirmation.value,
        }),
      });
      currentPassword.value = '';
      newPassword.value = '';
      confirmation.value = '';
      showNotice('Your password was updated.');
    } catch (requestError) {
      showNotice(requestError.message);
    }
  }

  async function claimConversation() {
    if (!selected) return;
    claimButton.disabled = true;
    clearNotice();
    try {
      const data = await request(`/admin/support/api/conversations/${encodeURIComponent(selected.id)}/claim`, { method: 'POST' });
      availability.value = data.agent_status || availability.value;
      updateSelected(data.conversation);
      conversations = conversations.map((item) => item.id === data.conversation.id ? { ...item, ...data.conversation } : item);
      renderConversationList();
      await refreshList();
      await loadTransferAgents();
    } catch (requestError) {
      showNotice(requestError.message);
      await refreshList();
    } finally {
      claimButton.disabled = false;
    }
  }

  async function sendReply(event) {
    event.preventDefault();
    if (!selected) return;
    const body = textarea.value.trim();
    const originalFile = fileInput.files?.[0] || null;
    let file = originalFile;
    if (!body && !originalFile) return;
    const fileKey = originalFile
      ? `${originalFile.name}:${originalFile.size}:${originalFile.lastModified}`
      : '';
    if (!pendingMessage || pendingMessage.body !== body || pendingMessage.fileKey !== fileKey) {
      pendingMessage = { body, fileKey, id: messageId() };
    }
    const original = selected;
    textarea.disabled = true;
    compose.querySelector('button[type="submit"]').disabled = true;
    if (originalFile) uploading.hidden = false;
    clearNotice();
    try {
      if (originalFile) {
        file = await window.FitySupportMedia?.compressImageForUpload(originalFile) || originalFile;
        if (file.size > 3 * 1024 * 1024) {
          throw new Error('Attachments must be 3 MB or smaller. Large photos are reduced automatically; try a smaller image if it still exceeds the limit.');
        }
      }
      const requestBody = file
        ? (() => {
          const formData = new FormData();
          formData.append('body', body);
          formData.append('client_message_id', pendingMessage.id);
          formData.append('attachment', file);
          return formData;
        })()
        : JSON.stringify({ body, client_message_id: pendingMessage.id });
      const data = await request(`/admin/support/api/conversations/${encodeURIComponent(selected.id)}/messages`, {
        method: 'POST',
        body: requestBody,
      });
      appendMessage(data.message);
      textarea.value = '';
      resizeReplyTextarea();
      fileInput.value = '';
      attachmentPreview.hidden = true;
      attachmentName.textContent = '';
      pendingMessage = null;
      refreshList();
    } catch (requestError) {
      showNotice(requestError.message);
    } finally {
      uploading.hidden = true;
      textarea.disabled = false;
      compose.querySelector('button[type="submit"]').disabled = false;
      if (selected === original) textarea.focus();
    }
  }

  async function closeConversation() {
    if (!selected || !window.confirm('End this conversation? The customer can then rate your support.')) return;
    clearNotice();
    closeButton.disabled = true;
    try {
      const data = await request(`/admin/support/api/conversations/${encodeURIComponent(selected.id)}/close`, { method: 'POST' });
      updateSelected(data.conversation);
      availability.value = data.agent_status || availability.value;
      await refreshList();
      if (data.next_conversation) await selectConversation(data.next_conversation);
    } catch (requestError) {
      showNotice(requestError.message);
    } finally {
      closeButton.disabled = false;
    }
  }

  function setDetailsVisible(visible) {
    detailsPanel.hidden = !visible;
    root.classList.toggle('has-details', visible);
    detailsToggle.setAttribute('aria-expanded', String(visible));
  }

  async function downloadTranscript() {
    if (!selected) return;
    downloadButton.disabled = true;
    try {
      const response = await fetch(
        `/admin/support/api/conversations/${encodeURIComponent(selected.id)}/transcript`,
        { credentials: 'same-origin', cache: 'no-store' },
      );
      if (!response.ok) throw new Error('The transcript could not be downloaded. Please try again.');
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = `fitystores-chat-${selected.id}.txt`;
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
      moreMenu.hidden = true;
      menuToggle.setAttribute('aria-expanded', 'false');
    } catch (requestError) {
      showNotice(requestError.message);
    } finally {
      downloadButton.disabled = !selected;
    }
  }

  async function copyConversationLink() {
    if (!selected) return;
    const url = new URL(window.location.href);
    url.searchParams.set('conversation', selected.id);
    try {
      await navigator.clipboard.writeText(url.href);
      showNotice('Conversation link copied.');
      moreMenu.hidden = true;
      menuToggle.setAttribute('aria-expanded', 'false');
    } catch {
      showNotice('Could not copy the link. Copy it from the browser address bar instead.');
    }
  }

  async function toggleNotifications() {
    if (notificationsEnabled) {
      notificationsEnabled = false;
      notificationsToggle.setAttribute('aria-pressed', 'false');
      notificationsToggle.setAttribute('aria-label', 'Enable browser notifications');
      notificationsToggle.title = 'Enable browser notifications';
      try { window.localStorage.setItem('fity-support-admin-notifications', 'false'); } catch { /* Storage can be disabled. */ }
      return;
    }
    if (!('Notification' in window)) {
      showNotice('This browser does not support desktop notifications.');
      return;
    }
    let permission = Notification.permission;
    if (permission === 'default') permission = await Notification.requestPermission();
    if (permission !== 'granted') {
      showNotice(permission === 'denied'
        ? 'Allow notifications in your browser settings to enable chat alerts.'
        : 'Browser notifications were not enabled.');
      return;
    }
    notificationsEnabled = true;
    notificationsToggle.setAttribute('aria-pressed', 'true');
    notificationsToggle.setAttribute('aria-label', 'Disable browser notifications');
    notificationsToggle.title = 'Notifications on — customer alerts appear when the inbox is in the background';
    try { window.localStorage.setItem('fity-support-admin-notifications', 'true'); } catch { /* Storage can be disabled. */ }
    clearNotice();
  }

  function showCustomerNotification(message) {
    if (
      !notificationsEnabled
      || document.visibilityState !== 'hidden'
      || message.sender_type !== 'customer'
      || !message.id
      || notifiedMessageIds.has(message.id)
      || !('Notification' in window)
      || Notification.permission !== 'granted'
    ) return;
    notifiedMessageIds.add(message.id);
    if (notifiedMessageIds.size > 200) {
      notifiedMessageIds.delete(notifiedMessageIds.values().next().value);
    }
    try {
      new Notification(message.sender_name || 'FityStores customer', {
        body: message.body || 'Sent an attachment.',
        tag: `fity-support-admin-${message.id}`,
      });
    } catch {
      notificationsEnabled = false;
      notificationsToggle.setAttribute('aria-pressed', 'false');
      notificationsToggle.setAttribute('aria-label', 'Enable browser notifications');
      notificationsToggle.title = 'Enable browser notifications';
      showNotice('Your browser could not display the chat notification.');
    }
  }

  function initializeNotifications() {
    try {
      notificationsEnabled = window.localStorage.getItem('fity-support-admin-notifications') === 'true';
    } catch {
      notificationsEnabled = false;
    }
    if (!('Notification' in window) || Notification.permission !== 'granted') {
      notificationsEnabled = false;
    }
    notificationsToggle.setAttribute('aria-pressed', String(notificationsEnabled));
    notificationsToggle.setAttribute(
      'aria-label',
      notificationsEnabled ? 'Disable browser notifications' : 'Enable browser notifications',
    );
    notificationsToggle.title = notificationsEnabled
      ? 'Notifications on — customer alerts appear when the inbox is in the background'
      : 'Enable browser notifications';
  }

  function insertEmoji(emoji) {
    const start = textarea.selectionStart;
    const end = textarea.selectionEnd;
    textarea.setRangeText(emoji, start, end, 'end');
    textarea.focus();
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
    emojiPicker.hidden = true;
    emojiToggle.setAttribute('aria-expanded', 'false');
  }

  function resizeReplyTextarea() {
    textarea.style.height = 'auto';
    const maxHeight = Number.parseFloat(window.getComputedStyle(textarea).maxHeight);
    const height = Math.min(textarea.scrollHeight, Number.isFinite(maxHeight) ? maxHeight : 145);
    textarea.style.height = `${height}px`;
    textarea.style.overflowY = textarea.scrollHeight > height ? 'auto' : 'hidden';
  }

  resizeReplyTextarea();
  availability.addEventListener('change', () => sendHeartbeat(availability.value));
  compose.addEventListener('submit', sendReply);
  searchInput.addEventListener('input', renderConversationList);
  sortSelect.addEventListener('change', renderConversationList);
  filterButtons.forEach((button) => {
    button.addEventListener('click', () => {
      selectedFilter = button.dataset.supportAdminFilter;
      filterButtons.forEach((item) => {
        item.setAttribute('aria-pressed', String(item === button));
      });
      renderConversationList();
    });
  });
  detailsToggle.addEventListener('click', () => {
    setDetailsVisible(detailsPanel.hidden);
    moreMenu.hidden = true;
    menuToggle.setAttribute('aria-expanded', 'false');
  });
  detailsClose.addEventListener('click', () => setDetailsVisible(false));
  notificationsToggle.addEventListener('click', () => {
    toggleNotifications().catch(() => showNotice('Browser notifications could not be changed.'));
  });
  menuToggle.addEventListener('click', () => {
    moreMenu.hidden = !moreMenu.hidden;
    menuToggle.setAttribute('aria-expanded', String(!moreMenu.hidden));
  });
  downloadButton.addEventListener('click', downloadTranscript);
  copyLinkButton.addEventListener('click', copyConversationLink);
  emojiToggle.addEventListener('click', () => {
    emojiPicker.hidden = !emojiPicker.hidden;
    emojiToggle.setAttribute('aria-expanded', String(!emojiPicker.hidden));
  });
  emojiPicker.querySelectorAll('button').forEach((button) => {
    button.addEventListener('click', () => insertEmoji(button.textContent));
  });
  mobileBack.addEventListener('click', () => {
    setDetailsVisible(false);
    root.classList.remove('is-chat-open');
  });
  root.querySelector('[data-support-admin-focus-availability]').addEventListener('click', () => {
    availability.focus();
    availability.scrollIntoView({ behavior: 'smooth', block: 'center' });
  });
  refreshButton?.addEventListener('click', refreshList);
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
      showNotice('Attachments must be 3 MB or smaller.');
      return;
    }
    clearNotice();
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
  textarea.addEventListener('input', () => {
    resizeReplyTextarea();
    if (!socket?.connected || !selected || compose.hidden) return;
    if (!agentTyping) {
      agentTyping = true;
      socket.emit('typing', { conversation_id: selected.id, typing: true, csrf_token: csrfToken });
    }
    clearTimeout(typingTimer);
    typingTimer = window.setTimeout(() => {
      agentTyping = false;
      if (selected) socket.emit('typing', { conversation_id: selected.id, typing: false, csrf_token: csrfToken });
    }, 1400);
  });
  textarea.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      compose.requestSubmit();
    }
  });
  claimButton.addEventListener('click', claimConversation);
  closeButton.addEventListener('click', () => {
    moreMenu.hidden = true;
    menuToggle.setAttribute('aria-expanded', 'false');
    closeConversation();
  });
  transferButton.addEventListener('click', transferConversation);
  noteForm.addEventListener('submit', addInternalNote);
  profileOpenButton?.addEventListener('click', (event) => {
    event.preventDefault();
    if (!profileDialog) {
      showNotice('Profile settings are unavailable. Refresh the page and try again.');
      return;
    }
    if (!profileDialog.open) {
      try {
        if (typeof profileDialog.showModal === 'function') profileDialog.showModal();
        else profileDialog.setAttribute('open', '');
      } catch {
        showNotice('Your browser could not open profile settings.');
        return;
      }
    }
    loadProfile();
  });
  profileDialog?.querySelector('[data-support-profile-close]')?.addEventListener('click', () => {
    if (typeof profileDialog.close === 'function') profileDialog.close();
    else profileDialog.removeAttribute('open');
  });
  profileForm?.addEventListener('submit', saveProfile);
  profileDialog?.querySelector('[data-support-name-request]')?.addEventListener('click', requestNameChange);
  profileDialog?.querySelector('[data-support-profile-image-upload]')?.addEventListener('click', uploadProfileImage);
  profileDialog?.querySelector('[data-support-password-change]')?.addEventListener('click', changePassword);
  document.addEventListener('keydown', (event) => {
    if (event.key === '/' && !event.ctrlKey && !event.metaKey && !event.altKey) {
      const target = event.target;
      if (target instanceof HTMLElement && !['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) {
        event.preventDefault();
        searchInput.focus();
      }
    }
    if (event.key === 'Escape') {
      moreMenu.hidden = true;
      emojiPicker.hidden = true;
      menuToggle.setAttribute('aria-expanded', 'false');
      emojiToggle.setAttribute('aria-expanded', 'false');
    }
  });
  document.addEventListener('click', (event) => {
    if (!(event.target instanceof Element)) return;
    if (!event.target.closest('.support-admin-actions')) {
      moreMenu.hidden = true;
      menuToggle.setAttribute('aria-expanded', 'false');
    }
    if (!event.target.closest('.support-admin-emoji-wrap')) {
      emojiPicker.hidden = true;
      emojiToggle.setAttribute('aria-expanded', 'false');
    }
  });

  initializeNotifications();
  sendHeartbeat(availability.value);
  ensureSocketClient();
  const linkedConversation = new URLSearchParams(window.location.search).get('conversation');
  refreshList().then(async () => {
    if (!linkedConversation) return;
    let conversation = conversations.find((item) => item.id === linkedConversation);
    if (!conversation) {
      try {
        const data = await request(
          `/admin/support/api/conversations/${encodeURIComponent(linkedConversation)}`,
        );
        conversation = data.conversation;
      } catch (requestError) {
        showNotice(requestError.message);
        return;
      }
    }
    if (conversation) selectConversation(conversation);
  });
  window.setInterval(() => {
    if (!socket?.connected) ensureSocketClient();
    refreshList();
  }, 2000);
  window.setInterval(sendHeartbeat, 20000);
  window.addEventListener('pagehide', markAgentAway);
})();
