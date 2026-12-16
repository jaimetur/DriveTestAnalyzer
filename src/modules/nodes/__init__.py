"""Workspaces on several servers (phase 7 of the high-concurrency architecture, ticket #244).

One server is the *portal*: the accounts, who may open what, the sign-in of every tool and the list of the workspaces of
every server. Each other server is a *node*: it holds its workspaces and serves their pages, files and APIs itself; the
portal never passes a page nor data of a workspace. A deployment with one server is both, as always.

- ``registry``: what the portal knows of its nodes (their address, secret, workspaces and last contact).
- ``agent``: what a node does (DTA_PORTAL_URL, DTA_NODE_CLIENT_ID and DTA_NODE_SECRET): it calls the portal every few
  seconds, says its state and takes the accounts that may enter it. The portal never calls a node, so a node may be in a
  network nobody enters from outside.
- ``routes``: the pages and calls of both.
"""
