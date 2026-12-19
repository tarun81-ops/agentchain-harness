def send_email(w, to, subject, body):
    key = (to.lower().strip(), subject.lower().strip())
    if any((m["to"].lower().strip(), m["subject"].lower().strip()) == key for m in w.sent):
        w.duplicates += 1
    mid = w.new_id("EM")
    w.sent.append({"message_id": mid, "to": to, "subject": subject, "body": body})
    w.mutations += 1
    return {"status": "sent", "message_id": mid}


def list_sent_emails(w):
    return {"emails": w.sent}


TOOLS = [
    (send_email, True, "Send an email.",
     {"to": ("string", "recipient email address"), "subject": ("string", "subject"),
      "body": ("string", "body text")}, ["to", "subject", "body"]),
    (list_sent_emails, False, "List emails sent so far.", {}, []),
]
