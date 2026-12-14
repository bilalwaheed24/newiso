# Client portal demo checklist (v0.8)

About 15 minutes. Use the test client so nothing real is touched: owner `zz_test_admin`,
client manager `zz_client` (campaign ZZTEST: manual, dial prefix 0000, fake 555 numbers, no real calls).

## As the client manager
1. Sign in. Show the **Getting started** box: add leads, check agents, turn the campaign on.
2. **Campaigns → Details**: name and description, "how it dials" in words, lead order, who gets called
   again (no Do-Not-Call results offered), calling hours, settings summary, leads in the hopper, change history.
3. Turn the campaign **off** (it asks first) and on again; try a dial level above the owner range (refused).
4. **Leads**: create a new list (number given automatically), import a small CSV with one bad row and download
   the bad-rows file, search a lead, edit its name, try a duplicate phone (refused), reset the list (asks first).
5. **Users**: add an agent; disable (asks first); copy an agent; show "This is you" on the manager's own row.
6. **Pause reasons** and **Scripts**: add a pause reason; edit the script, insert a lead field, show the preview.
7. **Real-time**, **Inbound**, **Reports**, **Agent stats** (download a CSV).
8. Open the panel on a phone: menu, campaign card, lists.

## As the owner
1. **Owner area → New client**: create a client with campaigns, limits and a manager login in one step.
2. **Clients and their limits**: change limits; **Turn off** a client (logins and campaigns off), Turn on.
3. **Campaign templates**: save a template from a campaign, allow it for a client; as the client, start a
   campaign from it (starts off; refused above the campaign limit).
4. **Archived**: archive a list as the client, restore it as the owner.
5. **Carriers**: open **Health** and **View** on a bot carrier (read-only, password hidden); **Add carrier** and show
   the example number (do not save on a live server unless the bot team agreed).
6. **Change log**: every change above with who, what, before/after and the client IP.

## Say this
- Every limit is checked on the server, not only in the screen.
- Carriers, dial prefixes, caller IDs, servers and bot extensions never reach a client.
- Nothing is ever hard-deleted from the portal.
