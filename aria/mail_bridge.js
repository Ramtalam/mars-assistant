// Bridge to the macOS Mail app (JavaScript for Automation).
// Called as: osascript -l JavaScript mail_bridge.js '<json request>'
// The request arrives as data in argv, never pasted into code.
function run(argv) {
  const req = JSON.parse(argv[0]);
  const Mail = Application('Mail');
  const out = (o) => JSON.stringify(o);

  function inboxes(filter) {
    const res = [];
    Mail.accounts().forEach((acct) => {
      const name = acct.name();
      if (!acct.enabled()) return;
      if (filter && filter.length && !filter.some((f) => name.toLowerCase().includes(f.toLowerCase()))) return;
      const inbox = acct.mailboxes().find((mb) => mb.name().toUpperCase() === 'INBOX');
      if (inbox) res.push({ account: name, mailbox: inbox });
    });
    return res;
  }

  function summary(m, account, mbName) {
    let snippet = '';
    try { snippet = (m.content() || '').replace(/\s+/g, ' ').slice(0, 240); } catch (e) {}
    return {
      id: 'mail:' + account + '|' + mbName + '|' + m.id(),
      account: account, from: m.sender(), subject: m.subject(),
      date: m.dateReceived().toISOString(), unread: !m.readStatus(), snippet: snippet,
    };
  }

  function findMsg(id) {
    const parts = id.replace(/^mail:/, '').split('|');
    const mid = parseInt(parts.pop(), 10);
    const mbName = parts.pop();
    const account = parts.join('|');
    const mb = Mail.accounts.byName(account).mailboxes.byName(mbName);
    const found = mb.messages.whose({ id: mid })();
    if (!found.length) throw new Error('Message not found: ' + id);
    return { m: found[0], account: account };
  }

  if (req.action === 'accounts') {
    return out(Mail.accounts().map((a) => ({ name: a.name(), emails: a.emailAddresses(), enabled: a.enabled() })));
  }

  if (req.action === 'list') {
    const items = [];
    inboxes(req.accounts).forEach(({ account, mailbox }) => {
      const conds = [];
      if (req.query) conds.push({ _or: [{ subject: { _contains: req.query } }, { sender: { _contains: req.query } }] });
      if (req.unread_only) conds.push({ readStatus: false });
      let msgs = mailbox.messages;
      if (conds.length === 1) msgs = mailbox.messages.whose(conds[0]);
      if (conds.length === 2) msgs = mailbox.messages.whose({ _and: conds });
      const n = Math.min(msgs.length, req.limit);
      for (let i = 0; i < n; i++) items.push(summary(msgs[i], account, mailbox.name()));
    });
    items.sort((a, b) => b.date.localeCompare(a.date));
    return out(items.slice(0, req.limit));
  }

  if (req.action === 'get') {
    const { m, account } = findMsg(req.id);
    return out({
      id: req.id, account: account, from: m.sender(), subject: m.subject(),
      to: m.toRecipients().map((r) => r.address()), cc: m.ccRecipients().map((r) => r.address()),
      date: m.dateReceived().toISOString(), body: (m.content() || '').slice(0, 20000),
      attachments: m.mailAttachments().map((a) => a.name()),
    });
  }

  if (req.action === 'compose') {
    const msg = Mail.OutgoingMessage({ subject: req.subject, content: req.body, visible: !req.send });
    Mail.outgoingMessages.push(msg);
    req.to.forEach((a) => msg.toRecipients.push(Mail.Recipient({ address: a })));
    (req.cc || []).forEach((a) => msg.ccRecipients.push(Mail.Recipient({ address: a })));
    if (req.from_account) {
      const emails = Mail.accounts.byName(req.from_account).emailAddresses();
      if (emails.length) msg.sender = emails[0];
    }
    (req.attachments || []).forEach((p) => {
      try {
        msg.content.attachments.push(Mail.Attachment({ fileName: Path(p) }));
      } catch (e) {
        Mail.make({ new: 'attachment', withProperties: { fileName: Path(p) }, at: msg.content.paragraphs.end });
      }
    });
    if (req.send) {
      delay(1.5);
      msg.send();
    } else {
      Mail.activate();
    }
    return out({ ok: true });
  }

  throw new Error('Unknown action: ' + req.action);
}
