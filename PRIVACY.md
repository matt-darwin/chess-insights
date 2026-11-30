# Privacy Policy: Chess Insights

_Last updated: 30 November 2026_

Chess Insights is a private, personal chess analytics dashboard. Access is limited to a
small number of invited people. This policy explains what information is handled when you
sign in and use it.

## Who operates it
Chess Insights is run by an individual for personal use, not by a company. For questions or
requests, use the **support email shown on the Google sign-in screen** for this app.

## Signing in
Access is protected by Google Cloud Identity-Aware Proxy (IAP). When you sign in with your
Google account, Google shares your **email address** (and a Google account identifier) with
the app. It is used only to:

- check that your account is on the list of people allowed to use the dashboard, and
- decide whether you may start data-maintenance tasks (only listed administrators can).

The app does not receive your Google password, contacts, files or any other Google data.

## Information stored by the app
- **Chess data:** publicly available game records for the configured Chess.com account(s),
  downloaded from Chess.com's public API, plus engine analysis of those games.
- **Run history:** when an administrator starts a sync or analysis task, their email
  address is recorded alongside that task so the run history shows who started it.

No other information about people who view the dashboard is stored by the app.

## Cookies and browser storage
- Google IAP sets a sign-in cookie so you stay signed in.
- The dashboard saves a few display preferences (such as table filters) in your browser's
  local storage. These stay on your device.

There is no advertising, no third-party analytics and no tracking.

## Service providers
- **Google Cloud** (region `us-east4`) hosts the app and handles sign-in. Google Cloud keeps
  standard request logs (for example IP address, browser type and the page requested) for
  security and troubleshooting, under its default retention.
- **SingleStore** (AWS `us-east-1`) hosts the database containing the chess data and run
  history.

Information is not sold, rented or shared with anyone else.

## Your choices
- You can stop using the dashboard at any time, and you can revoke the app's access from
  your Google account at <https://myaccount.google.com/permissions>.
- To have your access removed, or your email deleted from the run history, contact the
  operator using the support email shown on the sign-in screen.

## Changes
If this policy changes, the updated version will be published at this address with a new
"Last updated" date.
