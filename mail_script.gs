// MediGuide login-code mailer: sends each login code from your own Gmail. Free, up to 100 a day.
// Paste this into a new project at https://script.google.com and deploy it as a web app
// (steps in README.md, "Email for login codes"). The MediGuide server calls it over HTTPS,
// because Render's free plan blocks the normal email ports.

const KEY = "";  // a long random password; put the same text in MAIL_KEY on Render

function doPost(e) {
  let ask = {};
  try {
    ask = JSON.parse(e.postData.contents);
  } catch (err) {}  // not JSON: treated like a wrong key below
  if (!KEY || !ask || ask.key !== KEY) return answer({ error: "wrong key" });
  // Only a 6-digit code to one plain address, so even someone who learns the URL and the key
  // can't send anything else from your Gmail.
  const to = String(ask.to), code = String(ask.code);
  if (!/^[\w.+'-]{1,64}@[\w-]+(\.[\w-]+)+$/.test(to) || !/^\d{6}$/.test(code)) {
    return answer({ error: "bad email or code" });
  }
  try {
    MailApp.sendEmail({  // "10 minutes" matches CODE_SECONDS in app.py
      to: to,
      name: "MediGuide",
      subject: code + " is your MediGuide login code",
      body: "Your MediGuide login code is " + code + ". It expires in 10 minutes.\n\n" +
        "If you didn't ask for it, you can ignore this email.",
      htmlBody: "<p>Your MediGuide login code is</p>" +
        '<p style="font-size:28px;font-weight:bold;letter-spacing:4px">' + code + "</p>" +
        "<p>It expires in 10 minutes. If you didn't ask for it, you can ignore this email.</p>",
    });
  } catch (err) {  // for example Gmail's limit of 100 a day
    return answer({ error: String(err) });
  }
  return answer({ ok: true });
}

function answer(data) {
  return ContentService.createTextOutput(JSON.stringify(data))
    .setMimeType(ContentService.MimeType.JSON);
}
