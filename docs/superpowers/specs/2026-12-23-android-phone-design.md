# GHOSTGRID on an Android phone: design (short)

**Intent.** The owner wants to open GHOSTGRID from their own Android phone while away from home. My reading of why: chase cash drops and scan photos on the go.

**Goals**
- A GHOSTGRID icon on the home screen that opens full screen, same neon look.
- Private access from anywhere; the PC does all the AI work and must be on.
- One-time PIN to pair the phone; the PC can list and remove paired phones.
- Usable at phone width: swipeable tabs, large touch targets, camera/gallery scan.
- Server starts at login on the PC.

**Non-goals.** iOS, Play Store, other users, AI models on the phone, offline use.

**Anti-goals.** GHOSTGRID reachable from the public internet. Any phone request getting the page token without being paired. Changes to how the desktop app looks or behaves.

**Approaches considered**
1. Home-screen web app over Tailscale (picked): private, free, reuses the UI. Needs the Tailscale app on the phone.
2. Home-screen web app on a public tunnel: nothing to install, but exposes a login page to everyone.
3. Native/store app: most work, and still needs the PC.

**Rules**
- The main server stays on 127.0.0.1:7077. A second listener, 127.0.0.1:7079, serves phones; `tailscale serve` forwards HTTPS to it. Whether a request is "phone" is decided by which socket it arrived on, never by headers.
- On the phone listener everything except the pairing page, icons, manifest and service worker needs a pairing cookie (HttpOnly, Secure, SameSite=Strict). Only hashes of cookies are stored.
- PIN: 8 digits, made on the PC, valid 5 minutes, one use, dies after 5 wrong tries.
- SEEKER, GHunt, the OSINT tools, settings changes, API keys and PC-only actions are refused on phones. A PC-side switch, off by default, allows the OSINT tools, SEEKER and GHunt.

**My calls (not discussed).** Port 7079; PIN length and expiry; blocking settings and API keys on phones; systemd user service for autostart.

**Needs the owner at the PC.** Installing Tailscale (sudo) and signing in on both devices.
