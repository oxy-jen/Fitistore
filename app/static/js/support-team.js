(() => {
  const root = document.querySelector('[data-support-team]');
  if (!root) return;

  const agentList = root.querySelector('[data-agent-list]');
  const invitationList = root.querySelector('[data-invitation-list]');
  const nameChangeList = root.querySelector('[data-name-change-list]');
  const adminList = root.querySelector('[data-admin-list]');
  const notice = root.querySelector('[data-team-notice]');
  const dialog = root.querySelector('[data-invite-dialog]');
  const inviteForm = root.querySelector('[data-invite-form]');
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  async function request(url, options = {}) {
    const response = await fetch(url, {
      credentials: 'same-origin',
      cache: 'no-store',
      ...options,
      headers: {
        Accept: 'application/json',
        ...(options.body ? { 'Content-Type': 'application/json' } : {}),
        ...(options.method && options.method !== 'GET' ? { 'X-CSRFToken': csrf } : {}),
        ...options.headers,
      },
    });
    if (!response.headers.get('content-type')?.includes('application/json')) {
      throw new Error(response.redirected
        ? 'Your admin session expired. Sign in again to continue.'
        : 'Support team returned an unexpected response. Please try again.');
    }
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'The support team could not be updated.');
    return data;
  }

  function showNotice(message) {
    notice.textContent = message;
    notice.hidden = false;
  }

  function clearNotice() {
    notice.textContent = '';
    notice.hidden = true;
  }

  function actionButton(label, action, id, destructive = false) {
    const button = node('button', 'support-team-action', label);
    button.type = 'button';
    button.dataset.teamAction = action;
    button.dataset.teamId = String(id);
    if (destructive) button.dataset.destructive = 'true';
    return button;
  }

  function formatDate(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime())
      ? '—'
      : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
  }

  function renderAgents(agents) {
    agentList.replaceChildren();
    if (!agents.length) {
      agentList.append(node('p', 'support-team-loading', 'No support agents have been invited yet.'));
      return;
    }
    agents.forEach((agent) => {
      const card = node('article', 'support-team-agent');
      const top = node('div', 'support-team-agent-top');
      const avatar = node('span', 'support-team-avatar');
      if (agent.profile_image_url) {
        const image = node('img');
        image.src = agent.profile_image_url;
        image.alt = '';
        avatar.append(image);
      } else {
        avatar.textContent = (agent.display_name || 'A').slice(0, 1).toUpperCase();
      }
      const identity = node('div');
      identity.append(
        node('h3', 'support-team-agent-name', agent.display_name),
        node('p', 'support-team-agent-email', agent.email || agent.username),
        node('p', 'support-team-agent-email', `Login username: ${agent.username}`),
      );
      top.append(avatar, identity);
      card.append(top);

      const status = node(
        'span',
        'support-team-status',
        agent.active ? (agent.online ? 'Available' : agent.status) : 'Invited / inactive',
      );
      status.dataset.status = agent.online ? 'available' : agent.status;
      card.append(status);

      const stats = node('div', 'support-team-stats');
      [
        ['Active chats', agent.active_conversations],
        ['Resolved', agent.resolved_conversations],
        ['Rating', agent.average_rating ? `${agent.average_rating} / 5` : '—'],
      ].forEach(([label, value]) => {
        const item = node('div');
        item.append(node('strong', '', String(value)), node('span', '', label));
        stats.append(item);
      });
      card.append(stats);

      const actions = node('div', 'support-team-agent-actions');
      if (agent.active) actions.append(actionButton('Deactivate', 'active-off', agent.id, true));
      else if (agent.activated) actions.append(actionButton('Reactivate', 'active-on', agent.id));
      else actions.append(actionButton('Resend invitation', 'resend', agent.id));
      actions.append(actionButton('Remove agent', 'remove', agent.id, true));
      card.append(actions);
      agentList.append(card);
    });
  }

  function renderInvitations(invitations) {
    invitationList.replaceChildren();
    if (!invitations.length) {
      const row = node('tr');
      row.append(node('td', '', 'No active pending invitations.'));
      row.firstElementChild.colSpan = 5;
      invitationList.append(row);
      return;
    }
    invitations.forEach((invitation) => {
      const row = node('tr');
      row.append(
        node('td', '', invitation.display_name || 'Support agent'),
        node('td', '', invitation.username),
        node('td', '', invitation.email),
        node('td', '', formatDate(invitation.expires_at)),
      );
      const actions = node('td');
      actions.append(actionButton('Revoke', 'revoke-invitation', invitation.id, true));
      row.append(actions);
      invitationList.append(row);
    });
  }

  function renderNameChanges(changes) {
    nameChangeList.replaceChildren();
    if (!changes.length) {
      const row = node('tr');
      row.append(node('td', '', 'No pending name-change requests.'));
      row.firstElementChild.colSpan = 4;
      nameChangeList.append(row);
      return;
    }
    changes.forEach((change) => {
      const row = node('tr');
      row.append(
        node('td', '', change.agent_name),
        node('td', '', change.requested_name),
        node('td', '', formatDate(change.created_at)),
      );
      const actions = node('td');
      const approve = actionButton('Approve', 'approve-name', change.agent_id);
      approve.dataset.requestId = String(change.id);
      const reject = actionButton('Reject', 'reject-name', change.agent_id, true);
      reject.dataset.requestId = String(change.id);
      actions.append(approve, reject);
      row.append(actions);
      nameChangeList.append(row);
    });
  }

  function renderAdmins(admins) {
    if (!adminList) return;
    adminList.replaceChildren();
    admins.forEach((admin) => {
      const row = node('div', 'support-team-admin-row');
      const identity = node('div');
      identity.append(node('strong', '', admin.name), node('p', '', `@${admin.username}`));
      const label = node('label', 'support-team-toggle');
      const input = node('input');
      input.type = 'checkbox';
      input.checked = admin.can_manage_support_agents;
      input.dataset.teamAction = 'manager-permission';
      input.dataset.teamId = String(admin.id);
      label.append(input, document.createTextNode('Can manage support agents'));
      row.append(identity, label);
      adminList.append(row);
    });
  }

  async function loadTeam() {
    try {
      const data = await request('/admin/support/api/agents');
      renderAgents(data.agents || []);
      renderInvitations(data.invitations || []);
      renderNameChanges(data.name_change_requests || []);
      renderAdmins(data.administrators || []);
    } catch (error) {
      showNotice(error.message);
    }
  }

  async function performAction(target) {
    const id = target.dataset.teamId;
    const action = target.dataset.teamAction;
    let successMessage = '';
    if (action === 'remove' && !window.confirm(
      'Remove this agent? Their email and username will be available for a new invitation. '
      + 'Assigned chats will return to the waiting queue; past transcripts and audit records will remain.',
    )) return;
    target.disabled = true;
    try {
      if (action === 'active-on' || action === 'active-off') {
        await request(`/admin/support/api/agents/${id}/active`, {
          method: 'POST',
          body: JSON.stringify({ active: action === 'active-on' }),
        });
      } else if (action === 'resend') {
        await request(`/admin/support/api/agents/${id}/resend-invitation`, {
          method: 'POST',
          body: JSON.stringify({}),
        });
        successMessage = 'A new invitation was created. Email delivery starts automatically.';
      } else if (action === 'remove') {
        await request(`/admin/support/api/agents/${id}`, { method: 'DELETE' });
        successMessage = 'Agent removed. Their email and username can now be used for a new invitation.';
      } else if (action === 'revoke-invitation') {
        await request(`/admin/support/api/invitations/${id}/revoke`, {
          method: 'POST',
          body: JSON.stringify({}),
        });
      } else if (action === 'approve-name' || action === 'reject-name') {
        await request(`/admin/support/api/agents/${id}/name-change-requests/${target.dataset.requestId}`, {
          method: 'POST',
          body: JSON.stringify({ decision: action === 'approve-name' ? 'approved' : 'rejected' }),
        });
      } else if (action === 'manager-permission') {
        await request(`/admin/support/api/admins/${id}/support-management`, {
          method: 'POST',
          body: JSON.stringify({ allowed: target.checked }),
        });
      }
      await loadTeam();
      if (successMessage) showNotice(successMessage);
    } catch (error) {
      showNotice(error.message);
      if (action === 'manager-permission') target.checked = !target.checked;
    } finally {
      target.disabled = false;
    }
  }

  root.addEventListener('click', (event) => {
    const action = event.target.closest('button[data-team-action]');
    if (!action) return;
    performAction(action);
  });
  root.addEventListener('change', (event) => {
    const action = event.target.closest('[data-team-action="manager-permission"]');
    if (action) performAction(action);
  });

  root.querySelector('[data-invite-open]').addEventListener('click', () => dialog.showModal());
  root.querySelector('[data-invite-close]').addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });
  root.querySelector('[data-team-refresh]').addEventListener('click', loadTeam);
  inviteForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const submit = inviteForm.querySelector('button[type="submit"]');
    submit.disabled = true;
    try {
      const payload = Object.fromEntries(new FormData(inviteForm));
      await request('/admin/support/api/agents/invitations', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      inviteForm.reset();
      dialog.close();
      showNotice('Invitation created. Email delivery starts automatically.');
      await loadTeam();
    } catch (error) {
      showNotice(error.message);
    } finally {
      submit.disabled = false;
    }
  });

  loadTeam();
})();
