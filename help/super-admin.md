# Super Admin

Super Admin, for the `super-admin` role only, centralises the users and their access, the tabs and labels of the modules, the connections of the active test tools (Integration API) and the databases of the application. Portable packages and datasets are in [Administrator Config](administrator-config.md), the **Admin** tab, which admins open too.

## Presentation & Guide

```presentations
administration
guide:super-admin.md
```

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| Know what each role can do | [Roles](#roles) |
| <span class="guide-sub">↳ Delete items shared by others</span> | <span class="guide-sub">↳ [Deleting shared items](#deleting-shared-items)</span> |
| Create and manage the user accounts | [Users](#users) |
| Choose the modules each user sees | [Modules Profiles](#modules-profiles) |
| Choose which workspaces each user sees | [Workspace Groups](#workspace-groups) |
| Answer access requests | [Access Requests](#access-requests) |
| Choose which tools each user may enter (DT Analyzer, ETNA, GenBox...) | [Access per tool](#access-per-tool) |
| <span class="guide-sub">↳ Reset forgotten passwords</span> | <span class="guide-sub">↳ [Forgotten passwords](#forgotten-passwords)</span> |
| Rename the modules or change the look of the tool | [Interface Settings](#interface-settings) |
| Choose the figures of the Help presentations | [Presentations](#presentations) |
| Set up the AI comment writers | [AI Comment Writers](#ai-comment-writers) |
| Connect the active test tools of a customer | [Integration API](#integration-api) |
| Give a customer its own server, or move a workspace | [Workspace / Customer Servers](#workspace-customer-servers) |
| Protect, back up or browse the databases | [Database Management](#database-management) |
| <span class="guide-sub">↳ Protect and schedule the backups</span> | <span class="guide-sub">↳ [Backup Protection](#backup-protection)</span> |
| <span class="guide-sub">↳ Browse the tables of a database</span> | <span class="guide-sub">↳ [Database Viewer](#database-viewer)</span> |
| Watch the alarms and the figures of the server | [Alarms](#alarms) |
| Unlock a username, or ban and unban an address | [Sign-in Security](#sign-in-security) |
| Ask the users for their feedback and see what to improve | [User Feedback](#user-feedback) |
| Reset the application | [Reset Application](#reset-application) |
| Check the platform regularly | [Operational checklist](#operational-checklist) |
| Learn the tips and shortcuts | [Tips & shortcuts](#tips-shortcuts) |

## Roles

| Role | Available administration |
| --- | --- |
| `user-viewer` | Explore the permitted workspace features, datasets and App Logs, and generate jobs (PPTs with any filters, Scoring calculations, Network Insights analyses and exports, queries and reports). Cannot change the workspace: no uploading, deleting, reprocessing, stopping, mapping or clearing datasets, editing NR Modes, recreating combined tables, saving, renaming or deleting Designs, saved queries or Scoring jobs, and no access to Application Config or Workspace Config. |
| `user-editor` | edit Application Config and the active workspace's Workspace Config panels and follow up the Non-Qualified Calls; delete only the [shared items](#deleting-shared-items) they created; cannot upload datasets to a workspace, change their Active?, change the NQ Analysis Configuration or open Admin or Super Admin. |
| `admin` | edit Application Config and Workspace Config, upload and manage datasets (also their Active?), change the NQ Analysis Configuration and the table layout of the workspace in Non-Qualified Calls, and, in [Admin](administrator-config.md), export and transfer content for accessible workspaces and manage datasets; cannot import packages or open Super Admin. |
| `super-admin` | everything an admin does, import packages and export Full Environments, approve incoming server transfers and, in Super Admin, manage the users and their access (Modules Profiles and Workspace Groups), Interface Settings and Database Management, and reset the application. |

### Deleting shared items

PPT Designs, PPT Templates, Saved Scorings, Scoring Methodologies, the saved configurations of the Scoring & GAP Analysis report editor and the reports of [Reporting](reporting.md) are shared by the users of the workspace.

- **Who deletes them:** admins and super-admins delete any; the other roles only those they created. Otherwise **Delete** is disabled with a tooltip that says why.
- **Saved Scorings:** one belongs to the user who starred it, and until then to the user who calculated it last; only its owner, admins and super-admins unstar it. Deleting several at once deletes none when one belongs to another user, and the message names it.
- **Imported items** belong to their creator on the source server when that user is active here, otherwise to the importer (see [Matching and creators](administrator-config.md#matching-and-creators)).
- **Unknown creators:** each time a workspace opens, the items without a known creator (created before v0.8.3 or brought by a transfer from an earlier version) and those created by `system` (such as the starter content) are assigned to `super`, the super-admin every deployment starts with (also when that account no longer exists), so only admins and super-admins delete them; App Events records how many of each kind (`assign_unknown_creators`).
- **PPT Designs and PPT Templates** of an admin or a super-admin (or of `super`) are changed and deleted only by their creator and by super-admins, never by another admin (see [Who changes a Design](ppt-designer.md#who-changes-a-design)).

Only super-admins open Super Admin, so only they manage the accounts. The signed-in account cannot delete itself, and at least one active super-admin must remain. Access to [Application Config](app-config.md) and [Workspace Config](workspace-config.md) follows the roles above.

## Users

What each account can do, see and open comes from three independent settings, and access only ever adds up:

- **Role:** what it can do (see [Roles](#roles)).
- **Modules Profile:** which main modules it sees (see [Modules Profiles](#modules-profiles)).
- **Workspaces:** those of its [Workspace Groups](#workspace-groups) plus those granted to it individually. Super-admins open every workspace (their rows show **All workspaces**) and see every module unless given a Modules Profile (their **Modules Profile** offers **Full Access** above the profiles).

The **Users** table edits every account in place and saves each change at once:

- **User:** the name of the account (its username when it has none) above its username, ID, creation date and email address; the pencil edits first name, last name, username and email. A green dot on its initials marks a user online now (a page of the tool open in the last minute), updated while the page stays open.
- **Online:** a green **N online** pill beside the number of users counts the users online now, kept up to date as they come and go; a click on it lists them first (again to reverse), remembered like the sort of the columns.
  - The email receives the account's [Ticket Center](ticket-center.md#email-updates) updates, the activation of its access request and the links to choose a new password; each user also changes it with **Email preferences** in the user badge menu. Accounts of before v0.12.0 were given `first.last@ericsson.com` from their names (none when two accounts would share it): correct it where the real address differs.
- **Last Log-in:** date and time of its last sign-in, in the timezone of Application Runtime, above how long ago it was (*Never* before the first). Sign-ins recorded in App Events before v0.9.1 fill it in once.
- **Password**, **Role**, **Modules Profile** and **Active**. An empty password field keeps the current password.
- **Extra modules** (below its Modules Profile): main modules this user sees besides those of its profile, for example Scoring & GAP Analysis for one user of the Non-Qualified Calls profile. The summary lists them (*No extra modules* when none); the profile and its other users do not change. They travel with Users & Access and are recorded in App Events.
- **Workspaces:** its **Workspace Groups**, each listed with its workspaces, and its **Individual workspaces**; the summary names the groups and counts the individual workspaces. Super-admins grant any workspace individually.
- **Reset password** restores `super123`, `admin123` or `demo123` for the three bootstrap names and `Ericsson123` for any other account; the dialog shows the resulting password so it can be changed or communicated securely. **Delete** deletes the account.

Above the table:

- **New user**, at the end of the bar of search and filters, opens a dialog (name, username, email address, password, role, Modules Profile and workspaces) with **Cancel** and **Create user**. It shows the user's initials and suggests the email `name.surname@ericsson.com` from the names until another address is typed. A new user is active, with the default Modules Profile at first; a new super-admin, or a user who becomes one, sees every module until given a profile.
- **Search and filters:** by name or username, role, Modules Profile, Workspace Group (or none) or status; the status **Pending access requests** lists the inactive users waiting for activation after an [access request](#access-requests). The badge beside **Collapse** counts the users, or those listed (`10 of 16 users`).
- **Sorting:** click the title of any column but **Password**, again to reverse (an arrow shows it): **User** by name, **Last Log-in** most recent first (*Never* last), **Role** from `user-viewer` to `super-admin`, **Modules Profile**, **Active** active first, and **Workspaces**. The sort follows the changes made in the table, and the browser remembers it.
- **Changing several users:** tick users, or every listed user with the header box, and use the bar that appears: **Modules Profile…**, **Add to group…**, **Remove from group…**, **Role…**, **Activate** or **Deactivate**. Users that cannot change are left as they are and listed (an admin does not change super-admins, nobody deactivates their own account, and at least one active admin and one active super-admin remain).

## Modules Profiles

A profile is a set of main modules. Every user has exactly one and sees its modules, plus the **Extra modules** given to it in [Users](#users); a super-admin sees every module until given one (**Full Access** returns it to every module). **Modules Profiles** shows one card per profile, and every change on a card is saved at once for all its users:

- **Name** and **description**, edited in place.
- **Modules:** every main module as a chip with the icon, colour and title of its tab, in tab order (renaming or moving a tab in [Interface Settings](#interface-settings) changes the chips; profiles keep their modules). Click a chip to add or remove it; the counter shows how many the profile has.
- **Users:** gives the profile to several users at once and lists them. Like every list of users of the tool, it shows them by first and last name (username when they have none; the filter also finds usernames), the default users (super, admin and demo) first, tagged *default user*, with a line before the others. A user added leaves its previous profile, and one only removed gets the default profile (a super-admin, every module). Only super-admins give profiles to super-admins. The **Modules Profile** column of [Users](#users) follows at once, and the other way round.
- **Colour** (the coloured circle): marks the profile on its card, in the **Modules Profile** of each user and in Request Access.
- **Default:** the profile of users without one (created without choosing one, or whose profile was deleted). **Make default** moves it; the default profile cannot be deleted.
- **New Modules Profile** opens a dialog that creates a profile without modules or users; the bin deletes a profile.

A module that is in no profile is seen only by the super-admins without a profile, as a module added by a later version until it is added to the profiles that should have it. A module not shown to a user disappears from the main tabs and the Modules menu, and its pages and API answer 403; workspace switching, dataset uploads and processing remain available everywhere.

A new deployment starts with five profiles, in pink, blue, teal, green and purple: **Non-Qualified Calls** (**Workspace**, Non-Qualified Calls, **Reporting**, **Builders**, AI Assistant and Ticket Center), **Benchmarking** (every main module except Non-Qualified Calls), **All Modules** (every main module, the default one), **Reporting** (**Reporting**, AI Assistant and Ticket Center) and **Executive Reporting** (Scoring & GAP Analysis, **Reporting**, AI Assistant and Ticket Center). A deployment older than the last two gets them once, unless it already has a profile of that name; deleted or changed afterwards, they stay as they were left. Profiles are stored in the application database (`Modules Profiles` table, and each user's profile and extra modules in `Users`).

## Workspace Groups

A user opens the workspaces of all their groups plus those granted to them individually; super-admins open every workspace. **Workspace Groups** shows one card per group, and every change is saved at once:

- **Name** and **description**, edited in place.
- **Workspaces:** every workspace as a chip; click one to add or remove it.
- **Users:** adds or removes several users at once and lists them; super-admins are not listed. The **Workspaces** of each user in [Users](#users) follow at once, and the other way round; users also join or leave a group with the selection bar of [Users](#users).
- **New Workspace Group** opens a dialog that creates a group without workspaces or users; the bin deletes a group, keeping its users and their other workspaces.

**Workspace → Access** chooses, for each workspace, its Workspace Groups and the users granted it individually. Groups are stored in the application database (`Workspace Groups` and `Workspace Group Members` tables).

## Access Requests

**Request Access**, below the sign-in of the login page, lets a new user ask for access without an account. Its dialog asks for:

- **First name** and **Last name**, shown in [Users](#users);
- **Email address**, prefilled as `first.last@ericsson.com` until another is typed; only Ericsson addresses (`ericsson.com` or a subdomain) are accepted, and an existing user who leaves it empty keeps its own if it is of Ericsson;
- **Username:** the Ericsson signum, 7 letters starting with E (stored in capitals; sign-in ignores case);
- **Password**, typed twice;
- **Tools**: the tools wanted (DT Analyzer by default; the tool the user came from when a tool sent it to sign in), with **Why you need them**, for the administrator and the approvers (it goes in the email of the request and in the request of each other tool; see [Access per tool](#access-per-tool));
- **Workspaces**, at least one, as every tool is of a workspace: the [Workspace Groups](#workspace-groups) that open workspaces (for example DE or UK), as tiles with their description and workspaces;
- **Modules Profile**, required, only for DT Analyzer: one of the [Modules Profiles](#modules-profiles), as tiles with their description and modules.

**Other tools only:** the user is created inactive, in the Workspace Groups chosen and without DT Analyzer (an existing one keeps its access, confirms the request with its password and gets those groups once approved), and each tool is asked to its approvers, who are emailed. Once one of them grants it, the user is activated and enters that tool of those workspaces (and My tools), not DT Analyzer. With DT Analyzer too, the request follows the steps below and the other tools are asked to their approvers as well: their approval gives the tool, but only the administrator activates the user.

Nothing is preselected, and **Submit Request** is enabled only once every field is valid. It creates the user, inactive, as `user-editor`, in the chosen groups and profile, and says the administrator must activate it.

- **The email** goes to the administrator (the author of the application), copied to the approvers of the deployment and the requester, with the user, name, email, role, workspaces, profile, why the user needs the access (when written), time of the request and the address of the Super Admin page. With [Email Delivery](administrator-config.md#email-delivery) set up and **Access requests** checked, the tool sends it at once on the requester's behalf (replies go to the requester) and the dialog says so; otherwise, or if it fails, **Request Activation** opens it in the default mail application.
  - An **Approval needed** box that stands out (framed by lines, in capitals, in the mail application) asks an approver to approve by replying to all; an **After the approval** box asks the administrator to activate the user then. The tool's email lists the details in a table, each Workspace Group and the profile in bold with what they open, and ends with an **Open Super Admin** button (at the Public address of the server when set).
- **Activation:** with the user's **Active** switch in [Users](#users) (or **Activate** in its selection bar), where its profile and workspaces can also change. With **Access requests** checked, the user is emailed its activation, profile, Workspace Groups and a sign-in link, copied to the administrator and the approvers.
- **Existing users:** a signum that already has a user is warned of as soon as it is typed, and the dialog asks for its **Current Password** instead of a new one. The request updates the name, replaces its Workspace Groups and profile with those chosen (groups that open no workspace, individual workspaces and role stay), deactivates it and ends its sessions until reactivated; the email (**Access Changed**) also lists the previous workspaces and profile. Administrator accounts change their access in Super Admin, not with a request.
- **App Logs** records every request (`access_request`, or `access_change_request` for an existing user) and every email (see [Email Delivery](administrator-config.md#email-delivery)).

**Notices to super-admins.** After signing in and on any page (checked every few seconds with the poll of incoming transfers, every 30 seconds in a hidden tab), each super-admin is told, in a dialog like that of an incoming transfer, of the requests waiting for activation (name, username, time) and of the new [tickets](ticket-center.md#who-can-do-what) still **New** that other users opened and it has not opened (with their type); the dialog takes in what arrives while open.

- **Open Access Requests** opens [Users](#users) filtered on **Pending access requests**; **Open Ticket Center** (by the module title) lists the New tickets; **Close** closes it.
- Each request and ticket is told once to each super-admin, whatever button closes the dialog (App Logs `admin_notices_seen`, executed by the module of the page); a later request of the same user is told again.
- A request is pending until its user is activated; inactive editors and viewers of earlier versions count as pending since their creation. Users & Access carries each inactive user's pending request, and the **Admin Notices Seen** table of the application database keeps what each super-admin was told, so Application Config exports, transfers, backups and restores include it.

### Forgotten passwords

When [Email Delivery](administrator-config.md#email-delivery) is set up, **Forgot your password?**, below the sign-in of the login page, asks for the username and emails the user a link to choose a new password, also to a user whose access request still waits for activation.

- The link works once and for 60 minutes; a new one can be asked for after a minute. It opens the login page with **Choose a new password**, and the new password ends the open sessions of the user.
- A user without an email address is asked to contact the administrator, who can still reset the password from [Users](#users).
- App Logs records each link sent (`password_reset_requested`) and each password chosen with one (`password_reset`), as public actions of the sign-in page.

## Access per tool

DT Analyzer signs its users in to every Ericsson tool (see [Users signing in to the tools](integration-api.md#users-signing-in-to-the-tools)) and decides which tools each one may enter.

- **The tools of each user:** in [Users](#users), the **Tools** column shows each user's tools (with the role in each); **Tools** in its row changes them, and selecting several users gives or takes a tool to all at once. Super-admins have every tool.
- **What it changes:**
  - A user sent by a tool it does not have is not sent back to it: a page says so and offers to ask for it.
  - A user without DT Analyzer reaches only **My tools** and the tools it has.
  - A tool taken away signs the user out of it (its next renewal is refused, and the tool is told at once when it has a sign-out notification address).
  - The tokens of a tool carry only the tools of the user and its role in each (`tools`, `tool_roles`, `tool_role`).
- **When it starts:** every existing user keeps DT Analyzer, and every account created later gets it too; the other tools start with nobody.
- **The catalog** (**Integration API → Active Test Tools**, super-admins): each tool's title, description, colour, its **Launch Address**, its roles and its **approvers**, chosen from a list of the users by first and last name, who decide the requests for it besides the super-admins.
  - **Launch Address:** the page users open from **My tools** (the home page of the tool). The tool then sends them to DT Analyzer to sign in and gets them back at a **Sign-in Address** of its connection: two different addresses, both given by the owners of the tool.
- **Logos:** each tool can have a logo (PNG, JPEG, GIF, WebP or SVG, at most 512 KB), uploaded with **Upload Logo** in its row of the catalog (sent as soon as the image is chosen, no connection needed; **Change Logo** and **Remove Logo** once it has one) or with the registration of a client: a registration with only a tool and its logo saves the logo and registers no client. **My tools**, the sign-in page of the tool, the page of a tool the user lacks and Super Admin show it; without one, its initials in its colour. It travels with the catalog in the Users & Access exports, transfers, backups and restores; App Events records each change (`tool_logo_changed`).
- **Check the access to the tools** (same section): off, every active user enters every tool of the customers whose workspaces they can open; never those of another customer (see [Workspace / Customer Servers](#workspace-customer-servers)).
- **Requests:** a user asks for a tool from **My tools**, from the page of a tool it lacks or from [Access Requests](#access-requests); its approvers grant (choosing the role) or refuse it in **My tools → Requests to decide**, and the user is emailed (with Email Delivery and **Access requests** checked). A user can withdraw its own request still waiting.
  - **Workspaces:** the user opens the tool of the workspaces it has, and can ask for others with it (at least one when it has none). The approver sees them, and granting the tool gives them.
  - **Only a super-admin** grants a request with new workspaces from a user who has DT Analyzer, as it would open them in DT Analyzer too.
- **Transfers:** the catalog and the tools of every user travel with Users & Access (exports, transfers, backups and restores).
- **App Events:** `tool_access_requested`, `tool_access_request_decided`, `tool_access_request_withdrawn`, `tool_access_changed`, `tool_access_bulk_changed`, `tool_catalog_changed`, `tool_access_enforced_changed`, `tool_access_refused`, `user_activated_by_tool_approval`.

## Interface Settings

**Interface Settings** applies to every user. Its table has one row per main module, in tab order; drag a row by its handle (⠿) or use the arrows to move it, and the Modules menu, the Help navigation and the module chips of Modules Profiles follow. For each tab:

- **Module Title** and **Short title:** the name on the tab, and the one used on narrow windows and in the browser tab of its pages (empty uses the title; CDR Analysis, PPT Designer, Network Insights and AI Assistant always use the Module Title in the browser tab).
  - The Modules menu and the Help use the Module Title: a renamed module's chapter takes its new title in the Help navigation and as its heading, and the Help text names the module with it. Section headings keep their name so their links keep working; Workspace, Reporting and Builders, also ordinary words, change where the Help names the module as a link to its chapter or in bold.
- **Icon**, shown before the title, and **Colour**, the accent of the tab (its top line and icon when not selected, its gradient when selected); the default keeps the palette of the module.
- **Label** in the corner of the tab (for example ALPHA, BETA or NEW, or empty), its colour and an optional icon with its own colour. By default the modules in development are labelled and the stable ones (Workspace, CDR Analysis and PPT Designer) have none (see [Web Interfaces](web-interface.md#navigation)). Phones and other small screens never show the labels.

The Preview column draws each tab as it looks when not selected; colours show their hexadecimal value below them to copy or paste it. The **Module labels** switch (**Show a label on the tab of each main module**), off on a new deployment, shows or hides every label, and **Reset tabs and labels to defaults** restores the default order, titles, icons, colours and labels. Interface Settings travel with **App Config** in Import / Export, transfers, Full Environment packages and backups.

## Presentations

**Presentations** chooses the workspaces whose figures the [presentations of the Help](help.md#presentations) show (Overview, one-slider and roadmap, also in the Full Presentation): check one or several and **Save Presentations**. With none checked, they show those of the workspace with the most CDR rows.

- **Figures added up:** the CDRs (with their campaigns and the calls of the Data and Voice CDRs; a Speech CDR measures calls of the Voice one), the Network Inventories, the Vendor Mappings and the Non-Qualified Calls with their follow-up, RadioLogs RCA results and comments; the users and roles, the workspaces of the server with their campaigns, and the Help, tests and releases of the application complete them.
- **Where they are kept:** the server generates every presentation of the Help, with the pictures of its slides, into the `presentations` folder of the data directory (in Docker, the data volume), which keeps them across restarts and updates; none is kept with the application.
- **When:** always in the background, in about half a minute, so the application never waits. At start, when one is missing (a first start, or a new version that brings one), at once, the Help saying *The server is generating the presentations* meanwhile. When their figures, or the presentations of a new version, change: at the next start, the first time a signed-in user opens them in the Help and when this setting is saved; until then the Help shows the last ones. **Regenerate Presentations** generates them all again at once. The label of the panel says when they were generated, or *Generating…*.
- **Requirements:** Node.js with the packages of `tools/presentations`, a Chromium browser (that of [Configuration](configuration.md), else Chrome, Chromium, Brave or Edge) to draw the slides and LibreOffice to render them, all in the Docker image. Where one is missing the panel says so, **Regenerate Presentations** is disabled and the Help says why it shows no presentation.
- **App Events:** every change of the setting (`save_presentation_figures`), every **Regenerate Presentations** (`regenerate_presentations`) and every generation with who or what asked for it and why, or why it failed (`generate_presentations`, `generate_presentations_failed`).

### Demo Videos

The panel also shows the [demo videos](presentations.md#demo-videos) of the landing page and the Help: how many there are and when they were recorded, or the module being recorded.

- **How they are made:** the server starts a private demo instance of the tool, with the same code, in a folder of its own and with fictitious data only (Operator A to Operator D over eight quarterly campaigns, a team of placeholder users with months of tickets, call analyses and App Events). A headless Chromium uses each module live, with a visible pointer, typing and scrolling, while a narrator explains it; a cover opens each video, a title card each section and a *Thanks for watching* card closes it, with music of its own making. Nothing of the workspaces, users or settings of the server is shown, and the demo instance runs no schedule and sends nothing.
- **Narration and subtitles:** neural voices that run offline on the server narrate each video in English, Spanish of Latin America, French, Italian and Portuguese (Kokoro) and Spanish of Spain (a Piper voice), each a video of its own; the subtitles are in those languages and in German. The other languages say the English names of the tool, and the English words they keep (workspace, dataset, tickets), in English, as a speaker of that language says them; the voice of Spain says them in Spanish (*espacio de trabajo*, *Gestionar*, *los CDR*), from the glossary `tools/demo_videos/spanish_of_spain.json`, while the subtitles keep the names the screen shows.
- **When:** at start when one is missing, and at night (1:00 to 6:00) when what they show changed since they were recorded (a new version, the pages of the tool, the tours, the demo data or the voices of `tools/demo_videos`; a deployment that changes only the server leaves them as they are), always in the background, one module after the other and one recording at a time for the whole server. Only a Docker deployment records them on its own; a copy run from the sources, a mirror or a load-test stack records them only with **Regenerate Demo Videos**. **Regenerate Demo Videos** records every one again at once (several minutes per module).
- **Where they are kept:** the `demo-videos` folder of the data directory (in Docker, the data volume), outside the backups; the landing page keeps showing the last ones while new ones are recorded, and the video of a module that fails to record stays.
- **Requirements:** Node.js, a Chromium browser, FFmpeg, espeak-ng and the Kokoro and Piper voices of `tools/demo_videos`, all in the Docker image. Where one is missing the panel says so and **Regenerate Demo Videos** is disabled.
- **App Events:** every **Regenerate Demo Videos** (`regenerate_demo_videos`) and every recording with the videos made, those that failed and why (`generate_demo_videos`, `generate_demo_videos_failed`).

## AI Comment Writers

The writers of the generated comments of [PPT Designer](ppt-designer.md#generated-comments) (Generate comments for this slide or for all slides, and Auto comments). The rules always read the charts on the server; an LLM writer rewrites their facts, and every figure it writes must be one of them, or the rules comment is kept. The [AI Assistant](assistant.md) answers with the same engines: the enabled Kiro CLI and Claude, with their keys, models, effort and timeout (for each request of a question), the default one first in its engine selector; with none enabled, it asks nothing.

Three cards, side by side: the choosable writers, default writer and timeout; Kiro CLI (enabled or not, installed or not, and its installation); and Claude (enabled or not), each with key, model and (Claude) effort. **Save AI Comment Writers** saves all three.

| Setting | Effect |
| --- | --- |
| **Kiro CLI**, **Kiro Brief**, **Claude** | The writers users can choose. Without any, the rules write every comment |
| **Default writer** | Kiro CLI, Claude or Rules: the one Generate comments starts with and Auto comments use unless they choose another (Rules when it is not enabled) |
| **Timeout** | How long a writer may take for one slide (15–900 seconds, 120 by default) |
| **API key** (Kiro CLI and Claude) | **Each user's key** (each user saves their own in the user menu, **API keys**) or **Key of the server** (one key for everyone, saved here: empty keeps the saved one; **Remove key**, beside the field while a key is saved, removes it once you confirm, leaving the other settings). By default Kiro CLI takes each user's key and Claude the key of the server; without a key of the server, Claude uses the `ANTHROPIC_API_KEY` of the server. The account of the key used is charged |
| **Kiro model** | The model Kiro CLI uses (empty: Kiro's own default) |
| **Claude** | Its model (Claude Opus 5.5 by default, Sonnet 5.5 or Haiku 5.5) and effort (Medium by default). A request Claude declines goes to Anthropic's default fallback model |

**Installing Kiro CLI:**

1. **Open Artifactory** opens the screened Kiro CLI packages of the [Ericsson Artifactory](https://arm.seli.gic.ericsson.se/artifactory/proj-AmazonQ-Kiro-generic-local/kiro-cli/) in a new tab. Open the version you want (the [Kiro CLI release notes](https://kiro.dev/changelog/cli/) list them), then **Windows_WSL**, and download **kiro-cli.deb**, a Linux package despite the name of the folder, for the Linux server of the app; when the app runs on a Mac, download **Kiro CLI.dmg** (a Linux package never runs on macOS, and the message says so).
2. **Install Kiro CLI** installs that package (`.deb`, `.zip`, `.tar.gz`, the `kiro-cli` executable, or `.dmg` on a Mac, whose image is opened read-only to copy its kiro-cli programs; never a version downloaded from AWS), taking the kiro-cli program among the shell completions, icons and menu entries of the same name.
3. The server unpacks it into `tools/kiro-cli` of its configuration folder, which keeps it across restarts and image updates (in Docker, the config volume), checks that it runs on this server (the package must match its processor) and shows its version.

It is checked again every few minutes, so an update that breaks it shows here: while Kiro CLI is not installed, or no longer runs, a warning card in its section says so (and, when it is enabled, that the rules write the comments asked of it until it works). `DRIVETEST_ANALYZER_KIRO_CLI` points to a Kiro CLI already installed instead (a local run, a team server with `module add kiro_cli`). Kiro CLI runs headless (`kiro-cli chat --no-interactive`) with no tools trusted, in an empty folder, with the API key chosen above (Kiro's API keys must be enabled by the Kiro administrator; the credits come off the plan of the key used).

The keys are written to `ai-credentials.json` in the configuration folder, readable only by the server: never in the application database, exports, transfers or backups, and never shown again; on another server, save them there again. App Events records each change of the settings (`save_comment_writers`, with the key source of each writer and whether its server key was replaced or removed, never a key), each Kiro CLI installed or refused (`install_kiro_cli`, `install_kiro_cli_failed`) and the API keys each user saves or removes (`save_user_api_keys`).

## Workspace / Customer Servers

**Each workspace is a customer**, and nothing of one (users, tools or data) is ever seen from another. There is nothing to set up: a new workspace is a new customer, with its name. The **Workspace / Customer Servers** panel lists them with their server, its address and their connected tools.

| Who | Sees |
| --- | --- |
| A user | The workspaces given to them, and the tools they have **of those workspaces** |
| A tool | The hand-offs, files, events and webhooks of the workspace of its customer |
| A tool without customer | Nothing, and nobody enters it: shut, never open |

- **Example:** a user with DT Analyzer, ETNA and the workspace of Customer A enters that workspace and the ETNA of Customer A. The ETNA of Customer B refuses them, and a page says why. With the workspaces of both, they enter both.
- **Server of a customer:** customers are on the portal, or on a server of their own added in this same section (see [Servers of the customers](#servers-of-the-customers)).
- **Renaming a workspace** renames its customer. Its tools, hand-offs and accesses stay the same.
- **Changes count at once:** a workspace taken away from a user stops the tokens already given.
- **Super-admins** manage the platform and reach every customer.

### Servers of the customers

The workspaces can be on several servers. This one is then the **DT Analyzer Portal Server** (the portal): it keeps every account, who opens what and the sign-in of every tool. Each other server is a **node**: it holds the workspace of its customer, with their data, pages and calculations, which never pass through the portal. With one server nothing changes: the panel says *Only this server*.

- **Users:** they sign in once, in the portal. The workspaces of the nodes show in the workspace menu of the header, under **On other servers**: choosing one opens its server, already signed in.
- **Access:** given in [Users](#users) and [Workspace Groups](#workspace-groups) as for any workspace; those of a node show as *workspace · node*. A change reaches the node within half a minute, and whoever loses its access is signed out there.
- **What a node knows:** only the accounts that open one of its workspaces, and the super-admins, never a password.
- **The tools of its customers:** the node is told the tools of its workspaces, and nothing of any other customer. They exchange the analyses directly with it, never through the portal.
- **If the portal stops:** whoever is working in a node goes on; nobody new signs in until it is back.

**Add the server of a customer:**

1. Install DT Analyzer on the other server (see [Several servers](docker-deployment.md#several-servers)).
2. Here, write the **Customer** and its **Server address** (the one its users reach) and choose **Add Server**. **Change address** changes it later.
3. Copy the three settings shown into the `.env` of that server and start it. The secret shows only then; **New secret** gives another one.

Each node shows whether it is online (it calls the portal every 15 seconds; after a minute without a call it is *Not answering*), its version, workspaces, CPU, memory, disk and users. **Turn off** stops anybody entering it through the portal; **Remove** forgets it, and its workspaces stay whole on it.

**Move a workspace:** choose the workspace and the server it goes to.

- **Meanwhile** it is closed for everyone, so nothing is lost. It first waits for its background tasks to end (15 minutes at most).
- **Checked:** it opens in its new server only when its tables and files are exactly those it had; otherwise it opens again where it was, and the list says why.
- **After:** the same users open it. The passwords of its connections (RadioLogs RCA, Smart Orchestrator) are given again there, as each server encrypts its own.
- **The copy left** on the first server is closed, and shows under **Copies left here** (on that server) until a super-admin deletes it.
- **Between two nodes** the package goes through the portal.

## Integration API

The **Integration API** panel, for super-admins only, has two parts:

- **Active Test Tools**, first: how each tool shows in **My tools** (its logo, the address it opens at, its roles and approvers) and the switch of the access; see [Access per tool](#access-per-tool). Nothing there needs a connection.
- **Tool Connections**, below: each tool of a customer (its GenBox, ETNA, ATAS, SPECTRE or AURA) connected to DT Analyzer, to sign its users in or to receive cases. It signs in to the [Integration API](integration-api.md) and sees only the hand-offs of its own tool and customer. **Connect A Tool** opens folded under the list.

- **Connect A Tool**, folded until opened, across the whole panel in two groups. **The tool** (Tool, Workspace / Customer, Connection ID, Name and Logo, side by side on wide windows) and **Addresses given by the owners of the tool**, who build them when they connect it to DT Analyzer (only the Sign-in Addresses are needed for its users to sign in):
  - **Tool:** which tool it is.
  - **Connection ID:** the *Client ID* of the tool, as its owners call it: 3 to 40 lowercase letters, digits or hyphens, for example `genbox-prod`.
  - **Name:** optional.
  - **Workspace / Customer:** whose tool it is, required: the workspace it reads, and no other (see [Workspace / Customer Servers](#workspace-customer-servers)).
  - **Launch Address:** optional: the page its users open from **My tools**. A user with the tool of several customers sees one card for each.
  - **Logo:** optional: the logo of its tool (see [Access per tool](#access-per-tool)), chosen with **Choose Logo** and shown beside it before it is sent; it can also be uploaded or changed in **Active Test Tools** without connecting it.
  - **Sign-in Addresses:** one per line, the address of the tool that receives the users once DT Analyzer has signed them in with their account (and after signing them out); not the page the users open, which is the **Launch Address** of the tool. See [Users signing in to the tools](integration-api.md#users-signing-in-to-the-tools).
  - **Webhook Address:** optional, `https://` (or `http://` inside the network): where DT Analyzer tells the tool at once of a new or changed case; empty, the tool asks for its cases from time to time. See [Webhooks](integration-api.md#catalog-and-events).
  - **Case Address:** optional, with `{handoff_id}`: the page of the tool that shows one case, opened by **Open in <tool>**.
  - **Sign-out Notification Address:** optional: where the tool is told that a user signed out of DT Analyzer, was deactivated or deleted, or lost the tool, to close that user's session at once (else it ends within the hour).
- **Secrets:** shown once, after **Connect Tool** or **New Secret**, each with **Copy**: the client secret (DT Analyzer keeps only its hash; a new one stops the old one at once) and the webhook secret, which checks the signature of its webhooks. Enter them in the configuration of the tool.
- **Deactivate** / **Activate:** a deactivated connection and its tokens stop at once.
- **Contract:** buttons at the top of the panel open the **Interactive API Reference (Swagger UI)**, where every call can be tried with **Authorize**, the **API Reference (ReDoc)** and `openapi.json`, to hand to the owners of the tools. What each tool exposes is in [Integration with Ericsson Active Test Suite](integration-api.md#what-each-tool-exposes).

App Events records every tool connected, deactivated, activated or given a new secret (`integration_client_registered`, `integration_client_deactivate`, `integration_client_activate`, `integration_client_rotate`), never with the secret.

## Database Management

Database Management has two subsections: **Backup Protection** and **Database Viewer**.

### Backup Protection

> [!IMPORTANT]
> **Server-visible backup folders.** The folder picker shows storage visible to the server or container, not folders on the browser computer.

The top of **Backup Protection** shows:

- the stored backups and their total size, each with how many and how much are full and light;
- the free space of the backup folder's disk, with its size and use (in Docker, the host disk of the mounted data folder, not the container's; on macOS counting space the system frees on demand), red with a note under 50 GB;
- the last successful backup and the next scheduled one, each saying whether it is full or light;

and three cards: **Back up now**, **Restore** and **Scheduled backups**.

#### Backup content

**Backup content** chooses one or more content types and the workspaces they apply to. Each element is the same as its element of [Import / Export / Transfer](administrator-config.md#export-targets), and restoring it works like importing it (replace the items the destination has and add the others, or merge, as described there):

- **Configuration Content:** **Application database** (the shared application configuration, with the Scoring aggregation hierarchy, users, Modules Profiles, Workspace Groups and tickets), **Users & Access** and **Ticket Center**. The last two merge on restore, keeping the other users, settings and tickets.
- **Workspace Content:** **Workspace Database** (the databases of the selected workspaces), **Input** (raw dataset files) and **Output** (generated reports and PPT Designer jobs), both opt-in; then by module, as Current Workspace Content in Export: Auto-calculated Fields, Main Cities, Mappings & Reference Data, App Events, Designs, PPT Templates, Scoring & GAP Analysis Methodologies, Scoring & GAP Favourite Scorings (without their results), Scoring & GAP Report Templates, Scoring Export Panels, Scoring Excluded Calls, Network Insights Favourites, NQ Call Tracking, NQ Calls Configuration, Report Definitions and AI Assistant Glossary.
- **Selected by default:** Application database, Workspace Database, Designs, PPT Templates, Main Cities, Mappings & Reference Data, Scoring & GAP Analysis Methodologies, Auto-calculated Fields, Scoring Export Panels and Scoring Excluded Calls.
- **Storage modes:** the databases are carried as SQLite files (`application.db`, `database.sqlite`), written from PostgreSQL when they live there, so a backup restores on an installation that keeps them in SQLite or in PostgreSQL.
- **Earlier backups:** their methodologies also carry the Favourite Scorings and the report configurations, and restoring them still recovers those, adding the Saved Scorings the workspace does not have yet, each finding its CDRs by the SHA-256 of their files (waiting for those not processed there yet); their **Report Schedules** are restored too.
- **Workspaces:** the group lists only the workspaces you can access; Workspace Content applies to the selected ones and is left out when none is selected.
- **Paths:** Design, template and mapping JSON/CSV files use dedicated paths below `workspaces/<workspace name>/` in Backup and Export ZIPs, independent of the internal workspace folder name.

The menu widens beyond the selector on desktop to show descriptions, wrapping long text (also on mobile). The content, workspaces and folder are saved as they change (**Saved for the next backups**) and used by every next backup, scheduled ones included; **Save scheduler settings** saves only the timing.

#### Back up now

Choose the server-visible **Backup folder** with **Browse**, then **Backup Now**; the line below the selection says what that backup keeps. It first asks for a **Full backup** or a **Light backup** (without the workspace databases, Input and Output, so other content must be selected), with the size of the latest scheduled backup of each kind; **Cancel** makes none. The ZIP is created in the background, in the floating task card, keeping the Admin panel in place.

**Browse** opens a server-side directory picker limited to `APP_DATA_DIR` (directories visible to the host or Docker container, not the browser's computer), which can create a folder before selecting it. The default folder is `APP_DATA_DIR/scheduled-backups`.

#### Restore

1. Choose a server-visible **Backup folder**, the **Backup type** (**Full backups** or **Light backups**) and one of its ZIP files, from the `full` or `light` folder of the backup folder (or the backup folder itself, for backups copied there, which count as full); those made with **Backup Now** say so.
2. The application reads the backup's manifest (with a structural fallback for older ZIPs) to detect its content and workspaces, and shows an overwrite confirmation grouped into **Configuration Content**, **Workspaces** and **Workspace Content**.
3. Choose the parts and workspaces to restore only after reviewing that existing data will be replaced. Workspace Content is restored only in the selected workspaces, which must exist on this server with the same name (others are listed as *not on this server*); the workspaces left out keep their data. The restore runs in the floating task card.

The ZIP selector refreshes after an immediate backup and periodically while Admin is open, so completed scheduled backups appear without a reload.

#### Scheduled backups

- **Frequency:** hourly (at the minute of the **Execution time**), every 4 hours from its hour (01:30 runs at 01:30, 05:30, 09:30…), daily, weekly (with a weekday) or monthly (with a day of the month).
- **Light backups** (hourly, every 4 hours and daily): the backups between full ones leave the workspace databases, Input and Output out, and a full backup is made once a week on the **Full backup day** (its first backup). A full backup missed, because the server was off or had no room, is made at the next backup.
- **Folders:** full backups, scheduled or made with **Backup Now**, go to the `full` folder of the backup folder and light ones to `light`; older backups, all full, are moved from the backup folder of the schedule and the default one into `full` when the application starts (recorded in App Events).
- **Retention:** after each scheduled backup, the scheduler keeps every scheduled backup of the last **Days to keep** days (today included) and, of the full ones, the newest and the newest of each of the last **Weeks to keep** weeks and **Months to keep** months (this week and month included; 7 days, 4 weeks and 6 months by default), and deletes the other scheduled backups, recording them in App Events. Schedules saved before kept a number of backups, now the days those backups covered. Backups made with **Backup Now** are never deleted (remove those no longer needed from the folder); backups made before backups recorded who made them count as scheduled.
- **Planning:** below the settings the panel explains what the keep settings keep (with **Light backups**, the full backups are the weekly ones, named among the days kept), the dates a backup made today keeps, and the most light and full backups kept at once over the next year, with their space from the latest sizes, to size the folder.
- **Room:** before writing anything, a backup checks that the folder has room for the snapshot of its largest database (made there, one database at a time) and for the ZIP, estimated from the latest backup of the same content; on macOS the room counts what the system frees on demand (local Time Machine snapshots, caches), as its storage settings show. Without room it is not started; a scheduled one with **Light backups** on is made light instead. The reason shows below the tiles until a scheduled backup is made as configured, and is recorded in App Events.

Backups stay in the chosen folder of this server: copy them to other storage to keep them away from its disk. They complement infrastructure backups and portable Export packages.

**Cleanup.** Leftovers of interrupted work untouched for six hours (snapshots and partial ZIPs of killed backups, temporary folders of imports, exports, transfers and restores, CDR uploads unfinished after a week, temporary files of the workspace caches) are removed once a night between 00:00 and 07:00, after 15 minutes without users and while no import, export, transfer, backup, restore or CDR processing runs (after two days without a cleanup, at the next idle moment). Each backup also first clears what an interrupted backup left in its folder. App Events records what was removed and the space freed.

### Database Viewer

**Database Viewer** shows the global configuration tables, the active workspace database and the materialised combined CDR tables, the same whether they live in SQLite or PostgreSQL, grouped by ownership:

- **Config Tables:** global application configuration.
- **Workspace Tables:** templates, datasets, profiles, logs, workspace state, PPT selections, Design selected rows and PPT Designer jobs.
- **Individual Datasets:** one materialised table per dataset.
- **Combined CDR rows:** reporting acceleration tables by CDR type.

The **Table** picker lists the tables of each group by kind (Users & Access, Application, Datasets, PPT Designer & Templates, Scoring & GAP Analysis, Non-Qualified Calls, Reporting, Mappings & Maps, Query Builder, Ticket Center, AI Assistant, Workspace, and the Voice, Data, Speech or other datasets of each individual dataset), each kind in its colour; its search finds a table by title or database name (<kbd>Enter</kbd> opens the first one found, <kbd>Esc</kbd> closes it).

- **Rows:** 100 per page on the server (First/Previous/Next/Last), Excel-style distinct-value filters, active-filter chips, editing and deletion, and orphaned materialisation cleanup. A saved or deleted row applies to the active workspace at once and clears the analysis caches for later Design and Reporting requests: export first when changing production data by hand.
- **Read-only rows:** those of a CDR in its [columnar copy](workspace-management.md#columnar-copy-of-the-cdrs), and of a combined CDR table kept in the copies, show **View only**: CDRs stay as imported and change only by processing or mapping them again.
- **PPT Designer jobs** keep the PowerPoint history, each row with its PPT definition and applied filter snapshot.
- **PPT Templates** is the active workspace's `report_templates` table: each template name, technology, default flag, timestamps and CSV content. CSV templates are migrated automatically when their workspace opens; CSV copies are generated only for portable packages.

#### Operator Mappings and Vendor Mappings tables

**Operator Mappings** (`operator_mappings`) and **Vendor Mappings** (`vendor_mappings`) are workspace tables that explain why different source spellings appear as one Operator or Vendor in charts. Each row maps a `source_value` to its `canonical_value`: one row maps the canonical label to itself, the others map source aliases to it. Lookup is case-insensitive, and one source label cannot belong to two canonical groups of the same type. `source_value` is a primary key and cannot be edited here.

**Chart Mapping Groups** (`chart_mapping_groups`) identifies each group by `mapping_type` and `canonical_value` and holds its `position` and `color`. The position is the chart order (Operator order also drives Subscriber dimensions; Vendor order drives Vendor dimensions and the Vendor part of `Operator_Vendor`); the `#RRGGBB` colour gives a stable chart theme, with related shades for several campaigns or series. Neither aliases nor chart order rewrite source workbooks, CDR rows or combined CDR tables.

> [!WARNING]
> **Change labels in Workspace Config.** A row edit here is a single-row operation and can leave a group's aliases, identity or order inconsistent. Use [Operator Maps](workspace-config.md#operator-maps) or [Vendor Maps](workspace-config.md#vendor-maps) to give each name of the CDRs its label and to add, rename, colour, move or delete labels: renaming a label also updates exact references in Report Templates and saved Designs, and label changes clear chart caches. Both mapping types travel together as **Mappings & Reference Data** in exports, transfers and backups.

## Alarms

The **Alarms** panel, for super-admins only, below **Database Management**, watches the server against the goals of the [High-Concurrency Architecture](/documents/reports/high-concurrency-architecture):

| Alarm | Raised when | Severity |
| --- | --- | --- |
| Interactions | p95 from 3 / 6 s (20 requests or more, 3 over the limit); p99 from 15 / 30 s (50 and 3) | Warning / Critical |
| Calculations | p95 from 30 / 60 s; p99 from 90 / 180 s (5 requests or more, 2 over the limit) | Warning / Critical |
| Heavy work | p95 from 30 / 60 s; p99 from 90 / 180 s (2 requests or more, 2 over the limit) | Warning / Critical |
| Server errors | over 2% of the requests of the last 5 minutes ended in a server error (the answers of a server that is starting, after an update, do not count) | Critical |
| A job a user waits for is waiting | a calculation a user asked for on screen has not started after 2 s | Warning |
| A background calculation is waiting | a calculation in the background has not started after 15 minutes | Warning |
| PostgreSQL does not answer / Redis does not answer | the database or the shared cache does not answer | Critical |
| The control process does not answer | `dta-web-01-control` has been down or hung for 2 minutes and another process does its work ([how it works](docker-deployment.md#if-the-control-container-is-down)) | Critical |
| Disk used / Memory used | the data disk is over 85% full, or the memory of the server over 90% used | Critical |
| Redis removing values for room | Redis removes over 100 values a minute to keep new ones: the cache is too small | Warning |
| Addresses attacking the server | an address was banned in the last hour ([Sign-in Security](#sign-in-security)) | Critical |
| Usernames locked | several wrong passwords in a row locked a username in the last hour ([Sign-in Security](#sign-in-security)) | Warning |

- **Automatic requests:** an open page asks the server by itself, with nobody using it. These are counted apart: they are in none of the response times, errors nor alarms, which judge only what users ask for. They are:
  - **The checks every page repeats:** who is there, what runs in the background, how a job is going.
  - **A page that reads itself again:** Non-Qualified Calls does every minute.
  - **Anything a page asks** when nobody has touched it for 2 minutes.
- **User actions:** what **Last 24 Hours** counts. A click, a key that starts something or a page opened is one action, with everything it makes the server do.
  - **Type:** that of its heaviest part. Generating a PPT is one action of **Heavy work**, not a dozen requests.
  - **Time:** from its first request until its last answer, or until the job it launched ends. What the page reads later, as it is scrolled, adds no time.
  - **Requests:** the alarms, the status panel and the status bar still measure each request to the server, so their times are lower.
- **Visitors requests:** what is asked for without signing in, also in none of the response times nor alarms:
  - **Who they are:** robots that go round the internet, an expired session on its way to the login page, readers of the public pages (the landing page, Help, the link of a ticket).
  - **What is not a visitor:** signing in, and the tools and servers that identify themselves with their key.
  - **Errors:** a request of a visitor that fails counts among those of the users, so no error of the server is lost.
- **Alarm settings**, in four blocks:
  - **Response times:** each type of request has the **Goal**, **Warning** and **Critical** limit of its p95 and of its p99 (the time within which 95 and 99 of every 100 were answered), with the time of the last 5 minutes beside each.
    - **Interactions** (*Interactive*): pages, filters, opening a call. Goals of 1 s and 5 s.
    - **Calculations** (*Analytical*): Scoring, Network Insights, maps, and what a change of the filters of E2E Analysis works out (opening the module, a chart or a test are interactions). Goals of 10 s and 30 s.
    - **Heavy work** (*Heavy*): reports, exports, PPT, CDR processing, backups. Goals of 10 s and 30 s.
    - **By default** the warning is 3 times the goal and the critical limit 6 times; the panel says how many times each one is.
    - **Any value**, from 0.1 to 900 s: write it, or choose one with **▾**. The goal must be lower than the warning, and the warning lower than the critical limit. With a limit that is not in the list, the requests over it are counted approximately.
    - **From … requests … or more over the limit:** how many requests an alarm needs in 5 minutes, and how many of them slow.
    - **The goal raises no alarm:** it is what the status panel and **Last 24 Hours** show in green, each type of request with its own goal and limits.
  - **When an alarm starts and ends:** the minutes in a row over the limit that raise it (6 for the response times and 3 for the others, by default) and those under it that clear it (3). Each check looks at the last 5 minutes, so a single peak is seen in 5 checks in a row: 6 or more leave it out. Too few requests to judge break the streak and count towards clearing.
  - **Emails to the super-admins:** the alarms that send one, in two panels, **Warning** and **Critical**, with the response times in the same order in both; the reminder, the wait of the email of the end and the daily summary.
  - **Type of each request** (optional): the tool gives each request its type. **Change The Type Of A Request** lists those of the last two hours by their name, the slowest first, to choose another: an export that counts as an interaction, for example. **×** gives it back its own type. **Write them by hand** holds the same list as text, one per line (`heavy /api/ppt-designer/chart/*`), for addresses with `*`; the first line that matches wins.
- **Save Alarm Settings** applies changes at the next check and records them in App Events. The policy belongs to this server because workloads and notification rules differ between deployments. It is not a workspace template and does not travel with workspace exports, transfers or restores.
- **Who is told:**
  - **App Events:** every alarm raised or cleared (`server_alarm_raised`, `server_alarm_cleared`), with its figure and threshold.
  - **Email:** enable **Server alarms** in [Email Delivery](administrator-config.md#email-delivery) and choose the alarms that send one: every warning and critical alarm by default. Super-admins receive the active users and slowest requests with each alert. Reminders default to every 120 minutes. Only notified incidents receive a recovery email, after a 15-minute delay to group recurrences. The optional **daily summary**, at 08:00 UTC, tells what the last 24 hours were like, in the user actions of **Last 24 Hours**: how many (beside the day before), the errors of their requests, the users at once and the automatic jobs; the p95 and p99 of each type, of the day and of its slowest hour, with the share of the actions within each goal; the actions and the level of each hour, the busiest and the slowest ones; the alarms of the day, the addresses banned and usernames locked, and the CPU, memory, disk and job waits of the server.
  - **Status panel:** admins and super-admins see the alarms raised at the top of **Server**, each linking to this panel (see [Status bar and background tasks](web-interface.md#status-bar-and-background-tasks)).
- **The table of alarms:** each alarm with its threshold, its last figure and its state (since when it is raised, or when it was last cleared); a raised alarm whose figure is back under its limit says it goes back to normal within the minutes left.
- **Background jobs:** a job counts once it ends, with the time it worked (the time it waited for its turn is in **Job wait**).
  - **Launched by a user** (a PPT, a report, a scoring, a CDR processed, a backup…): in **Calculations** or **Heavy work**. In **Last 24 Hours** it is part of the action that launched it; in the status panel the request that launched it counts apart, in **Interactions**.
  - **Started by the server** (its schedules, what it prepares in advance, its upkeep): in **Automatic Jobs** of Last 24 Hours. So is each day of the RadioLogs RCA, also after **Run Now**: it takes minutes on a healthy server and nobody waits for it.
  - **In the alarms:** the alarms of the response times leave the jobs out: processing a CDR takes minutes on a healthy server. So Last 24 Hours can show a red **Heavy work** without an alarm. The jobs that wait too long have alarms of their own.
- **Last 24 Hours:** the figures of the server hour by hour, in your local time (the UTC hour shows over each one; the first row is the hour in progress), each in the colour of its level: green within its goal, yellow above it, orange a warning and red a critical figure, with the limits of the alarms (the CPU, without alarm, yellow from 70% and orange from 90%; memory and disk yellow in the 15 points below their limit; errors yellow with any, red over 2% of the requests). Actions (of each type too), automatic jobs, anonymous visits and users are bars against the busiest hour. The figures: **User Actions** (the sum of the three types; the pointer over them tells how many requests to the server they made) and the errors of their requests; for **Interactions**, **Calculations** and **Heavy work**, the actions and the p95 and p99 of each over all its actions of the hour, against the goal and limits of that type, and under the p99, in grey, the slowest action (**max**; it has no colour: a single action does not tell how the hour was) (`–` without any). An action shows in the hour it ended, about a minute later. The hours before the actions were counted show their requests, under a line that says so; the **Automatic Jobs** (the background jobs the server started by itself), the **Anonymous Visits** (the pages opened without signing in, see below; `–` in the hours before they were counted), the highest CPU and memory, the disk, the longest wait of a job a user waited for and the most users with a page open. The figures of every minute are kept 14 days in the **Server Samples** table, and the state of each alarm in **Server Alarms** (see [Database Viewer](#database-viewer)); they describe this server, so they are not exported, transferred, backed up or restored.
- **Anonymous Visits:** each page somebody opens without signing in counts once, with its images and requests.
  - **Pages:** the landing page, the sign-in page, the documentation (Help, Readme, Changelog, presentations and the pages of the API) and the Ticket Center. Any other page asks to sign in first, so it counts as the sign-in page.
  - **Also counted:** robots that open one of these pages, and users who reach the sign-in page before signing in.
  - **Not counted:** what a robot asks for that is not a page, and the pages of who has signed in.

## Sign-in Security

The **Sign-in Security** panel, for super-admins only, below **Alarms**, shows the addresses banned and the usernames locked, and what happened in the last 30 days.

- **Usernames:** 3 wrong passwords in a row lock the sign-in for 5 minutes, 3 more for 10, and twice as long each time, up to 24 hours.
  - **Meanwhile:** nobody signs in with that username, not even with the right password. Whoever is already signed in goes on working.
  - **Starts over:** with the right password, a new one ([Forgot your password?](#forgotten-passwords) or a reset by a super-admin), **Unlock**, or a day without wrong passwords.
- **Addresses:** one that attacks the server is banned for 1 hour, and twice as long each time it comes back, up to 7 days.

| Attack | Banned after |
| --- | --- |
| Wrong passwords, of any username | 20 in 10 minutes |
| Requests looking for weaknesses (`/.env`, `/wp-login.php`, …) | 3 in 10 minutes |
| Pages that do not exist | 40 in 10 minutes |
| Wrong keys or tokens of the Integration API | 60 in 10 minutes |
| Requests without signing in | 600 in a minute |

- **Addresses of an office:** many users can share one.
  - **Higher limits:** three times those of the table where somebody signed in during the last 30 days.
  - **Users already signed in** go on working from a banned address; only new sign-ins wait.
  - **Never banned:** the addresses and networks of that list. Add there those of your offices and VPN.
  - **Private networks** are never banned (behind a proxy they may be everybody): their attacks are only told.
- **Ban an address:** by hand, an address or a network such as `203.0.113.0/24`, for the hours you choose. **Unban** lifts any ban at once.
- **Who is told:** both are [alarms](#alarms), with their emails chosen in **Alarm settings**. The first email goes within a minute and the next ones together, every 15 minutes (the wait of the email of the end). The **daily summary** lists those of the day.
- **App Events:** `sign_in_locked`, `sign_in_unlocked`, `address_banned`, `address_unbanned`, `attack_detected`, `never_banned_addresses_saved`. Each failed sign-in keeps its address.
- **Tables:** **Sign In Locks**, **Network Addresses** and **Security Events** (kept 90 days). They describe this server, so they do not travel with exports or transfers.

## User Feedback

The **User Feedback** panel, for super-admins only, the last one of the page, asks the users what they think of the tool and shows what to improve first. What a user sees is in [Your feedback about the tool](web-interface.md#your-feedback-about-the-tool).

- **When the users are asked:**
  - **Enabled:** each user is asked every 30 days or 60 sign-ins, whichever comes first (both can be changed, and are saved at once). Turning it on starts the count of everybody: nobody is asked at that moment. It starts disabled.
  - **Request Feedback Now…:** asks the users with at least some days of use or sign-ins since their first sign-in (chosen by default), all users, the members of some Workspace Groups or chosen users (**Select all** marks every one), the next time they open a page, also with the automatic question disabled. The days and sign-ins of the dialog start as those of the automatic question and are for that request only. Receiving it starts the days and sign-ins of each user again.
  - **Both counts start again** when a user sends its feedback. **Remind me later** asks again after the 1, 4, 12 or 24 hours the user chooses. Discarding only one question starts both counts again.
  - **New accounts** start both counts from zero when they are activated for the first time, and a request does not reach them until they have signed in. An account deactivated and activated again keeps its counts.
  - **Never asked:** inactive accounts, the shared `demo` account, who discarded every question and the users without DT Analyzer (see [Access per tool](#access-per-tool)).
- **Figures** (of the last 30 or 90 days, a year, or all):
  - **Overall, Answers, To improve and Waiting for an answer:** the average of every score, how many users answered, the area with the lowest score and the users of a request who have not answered yet.
  - **Score by area:** the average of each area, the lowest first, with its change between the last two versions with feedback.
  - **What to improve first:** the areas with most scores of 1 or 2, with what the users wrote; *Response times* also shows the times measured now.
  - **By version:** the average of each area in each version of the tool, the newest first.
- **Feedback received:** each answer with its user, workspace, date, version, whether it was requested or automatic, its scores and texts.
  - **Reply:** writes to the user, for example to explain that something already exists or to ask what it meant, with the same formatted text as the comments of Non-Qualified Calls (headings, lists, bold, links, notes…), kept in the email and the dialog. The user gets it by email (see [Email Delivery](administrator-config.md#email-delivery); an answer to the email goes to the address of who wrote the reply) and in a dialog the next time it opens a page. **Mark as handled**, checked by default, marks the answer too. The replies stay under the answer, collapsed, with whether each was emailed and read (select one to open it); **Reply Again** sends another one.
    - **The user answers** from the dialog, or by email. An answer from the dialog reaches who replied in the same way, by email and in a dialog where it can be answered back, stays under the feedback in orange and marks it as not handled again.
  - **Open A Ticket:** opens an *Improvement* ticket in the [Ticket Center](ticket-center.md) with the answer, and marks it as handled.
  - **Mark As Handled:** for what needs no ticket; **Only those not handled yet** hides the rest.
- **Requests sent:** the last requests, with how many of the users asked have answered or discarded it.
- **Do not want to be asked:** the users who chose to discard every question, requests by hand too. **Ask Again** turns it on for one of them, its days and sign-ins from zero.

App Events records each answer, reminder, request, change of the settings and handled answer (`feedback_sent`, `feedback_left_for_later`, `feedback_requested`, `feedback_settings_changed`, `feedback_handled`, `feedback_reopened`, `feedback_discarded`, `feedback_turned_off`, `feedback_turned_on_again`, `feedback_replied`, `feedback_reply_read`, `feedback_reply_answered`). The answers are in the **User Feedback**, **User Feedback Turns**, **User Feedback Requests**, **User Feedback Discards** and **User Feedback Replies** tables (see [Database Viewer](#database-viewer)) and in the backups of the application database. They are the opinion about this server, so they are not exported nor transferred.

## Reset Application

> [!CAUTION]
> **Irreversible.** Resetting deletes every workspace and database and the whole config and data folders. Download an export from [Import / Export / Transfer](administrator-config.md#import-export-transfer) first, or copy a backup out of the data folder: backups stored inside it are deleted too.

**Reset Application**, in the Super Admin header, opens a confirmation listing what is deleted and the config and data folders of the deployment; it runs only after typing `RESET APPLICATION`. The application then:

- stops background work (dataset processing, queued jobs and Query Builder runs);
- deletes every workspace, the application database (users, Modules Profiles, Workspace Groups and settings) and the whole config and data folders, scheduled backups and transfer packages included, keeping the code and the shipped assets;
- with the data in PostgreSQL, deletes the schemas of the workspaces, of the registry and of the control state too (listed in its App Event); the next start moves the new databases again;
- starts as a new deployment, with an empty **Default** workspace and the default accounts;
- ends every session and opens the login page, which says the application was reset.

App Logs of the new deployment record who reset the application.

## Operational checklist

1. Replace bootstrap passwords.
2. Review workspace access periodically.
3. Back up configuration and data roots.
4. Test restoration with a non-production package.
5. Review App Logs after failures or permission changes.
6. Avoid manual Database Management edits unless the impact is understood.

## Tips & shortcuts

These gestures speed up the administration pages. The shortcuts that work everywhere are in [Web Interfaces](web-interface.md#tips-shortcuts).

| To… | Do this |
| --- | --- |
| Sort the users | Click the title of a column (but **Password**); click it again to reverse the order |
| Change many users at once | Tick them, or every listed user with the header box, and use the bar that appears |
| Reorder the main tabs in **Interface Settings** | Drag a row by its handle (⠿), also on touch, or use its arrows |
| Open a table in the **Database Viewer** | Type part of its title or database name in the search of the **Table** picker and press <kbd>Enter</kbd> to open the first one found; <kbd>Esc</kbd> closes the picker |
| Import a package (**Admin → Import / Export / Transfer**) | Drop the ZIP or JSON file on the **Import** zone, or click it to choose it |
