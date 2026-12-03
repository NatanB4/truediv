# TrueDiv contributor instructions

The Python engine reads visible inventory cells and Client.txt locally. Electron and Vue display the results. The price server supplies league-specific quotes. Keep engine modules independent of the UI.

- Never read, write or inject game process memory. Treat the game configuration on disk as read-only. Use it only to suggest the inventory key once. Remember whether the player confirmed or dismissed it.
- Capture passively by default. The only permitted input is the confirmed inventory key on a map exit detected in Client.txt. If the inventory is visible, read it without input. Otherwise check game focus before every keypress, open it, confirm the grid, capture it and close only the inventory TrueDiv opened. Never move the mouse or send another key.
- Match official catalog art deterministically. Only stack digits may use the local kNN exemplars. For unique items, the CPU MobileNetV2 extractor and locally trained heads may shortlist candidates using synthetic examples from catalog icons. Normalized correlation makes the final decision. Keep recognition offline. All other item recognition uses deterministic icon matching.
- Keep player data local. Network updates fetch catalogs and prices. Sharing a labeled cell requires explicit opt-in, off by default. Send only fixed-size raw 64×64 RGB pixels, strict bounded metadata and an installation identifier anonymized with HMAC. Limit size and frequency. Never send full captures, chat or account data. Validate imports again in quarantine, generate filenames server-side and use a header for administrative credentials.
- Use synthetic fixtures and isolated temporary storage. Tests must never contact production. Keep secrets, player captures, databases and logs out of Git.
- Set up Python and Node and run the checks described in README.md. Changes to capture, retention or network behavior must update both language editions.
