# Security and Session Control

## 1. Purpose

This document explains the login, logout, session, and kiosk protection behavior used by the app.

The goal is to keep the kiosk safe, private, and deterministic:

- only a valid employee can enter the kiosk flow
- the browser must not keep sensitive pages in a reusable cache
- returning to a protected page after logout must not reveal the previous employee state
- the system should be consistent across refresh and reload events

---

## 2. Login flow

### Entry point

The app starts with the login page.

The employee is asked to enter an employee id value. The app validates the submitted value and resolves the employee session.

### Session handling

The app uses a kiosk session cookie to maintain the current login context.

The cookie name is:

- `kiosk_session`

This keeps the kiosk tied to the local operator session rather than relying on browser or page-level memory.

---

## 3. Logout flow

### Logout behavior

The logout route clears the active employee context and redirects the user back to the login state.

The behavior is intentionally strict:

- the current kiosk session is ended
- the employee must authenticate again before returning to protected pages
- protected manufacturing and dashboard routes cannot be reused with a stale session

### Security effect

This means the employee cannot simply go back after logout and still see old route data by just using the browser history or previous page state.

---

## 4. Response protection

### No-store headers

A special response function adds the following headers to sensitive pages:

- `Cache-Control: no-store, no-cache, must-revalidate, max-age=0`
- `Pragma: no-cache`
- `Expires: 0`

This is important for kiosk security because it prevents pages from being stored in browser cache and being re-opened later in an unsafe way.

### Why this matters

Even if the employee returns to the browser later, the kiosk page should not be restored from browser cache as a usable authenticated state.

---

## 5. Preventing return to old data after logout

The application uses several protections together:

1. session cookie is tied to the active login flow
2. logout removes the session state
3. protected pages are rendered only when the employee context is valid
4. no-store headers prevent cache reuse of sensitive pages
5. the login page is the only safe entry point after session termination

### Result

An employee who logs out cannot return to prior sensitive manufacturing pages and see the old data through browser state or cached page reuse.

---

## 6. Security assumptions

The kiosk security model assumes:

- the kiosk terminal is a shared device
- no session data should be trusted from browser storage alone
- the application must redirect to a fresh login state after logout
- the app should never allow page reuse from history or cached documents to represent a valid active employee session

---

## 7. Recommended checks

When validating security behavior, the following checks should be run:

| Check | Expected result |
| --- | --- |
| Login with valid employee id | Access granted |
| Login with invalid or empty id | No protected page access |
| Logout from dashboard | Session cleared |
| Refresh after logout | Forced back to login state |
| Browser back button after logout | Protected data not visible |
| Cache restore after logout | No usable prior page state |

---

## 8. Security summary

The kiosk uses a simple but effective protection model:

- short-lived authenticated session
- logout clears the active employee context
- no-store response headers prevent browser caching of sensitive content
- the login page is the only safe continuation point after logout

This is the practical security boundary for the kiosk app.
