"""Main module tabs: their order, title, icon, colour and corner label.

Super-admins choose in Admin → Interface Settings, for every main module, its
position among the main tabs (also followed by the Modules menu, the Help
navigation and the modules of Modules Profiles), its title and short title for narrow
windows, its icon and colour, and the label shown in its corner: the label text
(empty for none), its colour and an optional predefined icon with its own
colour. The label text is drawn in white or dark ink, whichever reads better on
the chosen colour.
"""
from __future__ import annotations

import json
import re
from typing import Any

MODULE_LABELS_STATE_KEY = 'module_tab_labels_v1'
MAX_LABEL_LENGTH = 10
MAX_TITLE_LENGTH = 40
MAX_SHORT_TITLE_LENGTH = 20

# Main modules in tab order, with the name shown in Interface Settings.
MAIN_MODULES: tuple[tuple[str, str], ...] = (
    ('workspace', 'Workspace'),
    ('datasets-analysis', 'CDR Analysis'),
    ('ppt-designer', 'PPT Designer'),
    ('scoring', 'Scoring & GAP Analysis'),
    ('network-insights', 'Network Insights'),
    ('non-qualified-calls', 'Non-Qualified Calls'),
    ('e2e-analysis', 'E2E Analysis'),
    ('reporting', 'Reporting'),
    ('builders', 'Builders'),
    ('assistant', 'AI Assistant'),
    ('ticket-center', 'Ticket Center'),
)
# Main modules the tool no longer has, by the key their App Events and tickets keep: their title, for that history only.
RETIRED_MODULES: dict[str, str] = {'ppt-reporting-old': 'PPT Reporting (old)'}

# What each main tab links to and its default title, short title, Modules menu
# name, icon, colour (the accent of the module palette) and Help chapters. A tab
# opens without a workspace when its module does not use one (``needs_workspace``).
MODULE_TABS: dict[str, dict[str, Any]] = {
    'workspace': {'css': 'module-tab-workspace', 'href': '/workspace', 'title': 'Workspace', 'short_title': 'Workspace',
                  'nav_title': 'Workspace Management', 'tab_icon': 'workspace', 'tab_color': '#08736D',
                  'docs': ('workspace-management.md',), 'needs_workspace': False},
    'datasets-analysis': {'css': 'module-tab-datasets-analysis', 'href': '/datasets-analysis', 'title': 'CDR Analysis',
                          'short_title': 'Analysis', 'nav_title': 'CDR Analysis', 'tab_icon': 'datasets-analysis',
                          'tab_color': '#1F6FBF', 'docs': ('datasets-analysis.md',)},
    'ppt-designer': {'css': 'module-tab-ppt-designer', 'href': '/ppt-designer', 'title': 'PPT Designer',
                       'short_title': 'Designer', 'nav_title': 'PPT Designer', 'tab_icon': 'ppt-designer',
                       'tab_color': '#7751B9', 'docs': ('ppt-designer.md',)},
    'scoring': {'css': 'module-tab-scoring', 'href': '/scoring', 'title': 'Scoring & GAP Analysis', 'short_title': 'Scoring',
                'nav_title': 'Scoring & GAP Analysis', 'tab_icon': 'scoring', 'tab_color': '#176E77',
                'docs': ('scoring-gap-analysis.md',)},
    'network-insights': {'css': 'module-tab-network-insights', 'href': '/network-insights', 'title': 'Network Insights',
                         'short_title': 'Network', 'nav_title': 'Network Insights', 'tab_icon': 'network-insights',
                         'tab_color': '#4F46E5', 'docs': ('network-insights.md',)},
    'non-qualified-calls': {'css': 'module-tab-non-qualified-calls', 'href': '/non-qualified-calls',
                            'title': 'Non-Qualified Calls', 'short_title': 'NQ Calls', 'nav_title': 'Non-Qualified Calls',
                            'tab_icon': 'non-qualified-calls', 'tab_color': '#B0234F', 'docs': ('non-qualified-calls.md',)},
    'e2e-analysis': {'css': 'module-tab-e2e-analysis', 'href': '/e2e-analysis', 'title': 'E2E Analysis',
                     'short_title': 'E2E', 'nav_title': 'E2E Analysis', 'tab_icon': 'e2e-analysis', 'tab_color': '#0F7C8C',
                     'docs': ('e2e-analysis.md',)},
    'reporting': {'css': 'module-tab-report-jobs', 'href': '/reporting', 'title': 'Reporting', 'short_title': 'Reporting',
                  'nav_title': 'Reporting', 'tab_icon': 'reporting', 'tab_color': '#2E8C58', 'docs': ('reporting.md',)},
    'builders': {'css': 'module-tab-chart-builder', 'href': '/chart-builder', 'title': 'Builders', 'short_title': 'Builders',
                 'nav_title': 'Builders', 'tab_icon': 'builders', 'tab_color': '#B85B20',
                 'docs': ('chart-builder.md', 'query-builder.md')},
    # Ticket Center was called Bugs Report: its former address, /bugs-report, redirects to /tickets.
    'ticket-center': {'css': 'module-tab-ticket-center', 'href': '/tickets', 'title': 'Ticket Center', 'short_title': 'Tickets',
                      'nav_title': 'Ticket Center', 'tab_icon': 'ticket-center', 'tab_color': '#DC2626',
                      'docs': ('ticket-center.md',), 'needs_workspace': False},
    'assistant': {'css': 'module-tab-assistant', 'href': '/assistant', 'title': 'AI Assistant', 'short_title': 'AI Assistant',
                  'nav_title': 'AI Assistant', 'tab_icon': 'assistant', 'tab_color': '#0E7490', 'docs': ('assistant.md',)},
}

# Icons a main tab can show before its title (24 x 24, drawn with lines).
TAB_ICONS: dict[str, dict[str, str]] = {
    'workspace': {'label': 'Folder (Workspace)',
                  'd': '<path d="M3 7.5A2.5 2.5 0 0 1 5.5 5H9l2 2h7.5A2.5 2.5 0 0 1 21 9.5v7a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 16.5z"/><path d="M3 10.5h18"/>'},
    'datasets-analysis': {'label': 'Database search (CDR Analysis)',
                          'd': '<ellipse cx="10" cy="5.5" rx="6" ry="2.5"/><path d="M4 5.5v9c0 1.4 2.7 2.5 6 2.5M16 5.5v4M4 10c0 1.4 2.7 2.5 6 2.5"/><circle cx="17" cy="15.5" r="3"/><path d="m19.2 17.7 2.3 2.3"/>'},
    'ppt-designer': {'label': 'Designer (PPT Designer)',
                       'd': '<rect x="3" y="3" width="8" height="10" rx="1.5"/><rect x="13" y="3" width="8" height="6" rx="1.5"/><rect x="13" y="11" width="8" height="10" rx="1.5"/><rect x="3" y="15" width="8" height="6" rx="1.5"/>'},
    'scoring': {'label': 'Trophy (Scoring)',
                'd': '<path d="M8 4h8v5a4 4 0 0 1-8 0z"/><path d="M8 6H5.5a3 3 0 0 0 3 4M16 6h2.5a3 3 0 0 1-3 4M12 13v4M8.5 21h7M10 17h4v4h-4z"/>'},
    'network-insights': {'label': 'Antenna (Network Insights)',
                         'd': '<circle cx="12" cy="9" r="1.6"/><path d="M12 10.6V21M9 21l3-9 3 9M8.6 5.6a4.8 4.8 0 0 0 0 6.8M15.4 5.6a4.8 4.8 0 0 1 0 6.8M5.8 2.8a8.8 8.8 0 0 0 0 12.4M18.2 2.8a8.8 8.8 0 0 1 0 12.4"/>'},
    'non-qualified-calls': {'label': 'Failed call (Non-Qualified Calls)',
                            'd': '<path d="M5 4h3l2 5-2.5 1.5a11 11 0 0 0 6 6L15 14l5 2v3a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2"/><path d="m15 3 6 6M21 3l-6 6"/>'},
    'e2e-analysis': {'label': 'End to end (E2E Analysis)',
                     'd': '<circle cx="5" cy="12" r="2.5"/><circle cx="19" cy="12" r="2.5"/><path d="M7.5 12h3l1.5-4 2 8 1.5-4h1"/>'},
    'reporting': {'label': 'Scheduled mail (Reporting)',
                  'd': '<rect x="2.5" y="5" width="14" height="11" rx="2"/><path d="m3 6.5 6.5 5 6.5-5"/><circle cx="17.5" cy="16.5" r="4"/><path d="M17.5 14.6v2l1.3 1"/>'},
    'builders': {'label': 'Wrench (Builders)',
                 'd': '<path d="M14.7 6.3a4 4 0 0 0-5.3 5.3L3.5 17.5a2 2 0 0 0 2.9 2.9l5.9-5.9a4 4 0 0 0 5.3-5.3l-2.5 2.5-2.4-.5-.5-2.4z"/>'},
    'ticket-center': {'label': 'Ticket (Ticket Center)', 'd': '<path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h15A1.5 1.5 0 0 1 21 7.5V10a2 2 0 0 0 0 4v2.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 16.5V14a2 2 0 0 0 0-4z"/><path d="M15 6.5v2M15 11v2M15 15.5v2"/>'},
    'assistant': {'label': 'Chat with a sparkle (AI Assistant)',
                  'd': '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h7A2.5 2.5 0 0 1 16 5.5V11a2.5 2.5 0 0 1-2.5 2.5H9l-4 3.5v-3.5A2.5 2.5 0 0 1 4 11z"/><path d="M18.5 11.5l.9 2.4 2.4.9-2.4.9-.9 2.4-.9-2.4-2.4-.9 2.4-.9z"/><path d="M8 7.5h5M8 10h3"/>'},
    'bug': {'label': 'Bug',
            'd': '<path d="M9 7.5a3 3 0 0 1 6 0z"/><rect x="7" y="7.5" width="10" height="12" rx="5"/><path d="M12 11v8.5M7 12H3.5M20.5 12H17M7.6 16.5 4.5 18.5M16.4 16.5l3.1 2M7.4 9 4.5 7M16.6 9l2.9-2M10 4.5 9 3M14 4.5 15 3"/>'},
    'bar-chart': {'label': 'Bar chart', 'd': '<path d="M4 20h16M7 16v-5M12 16V6M17 16v-8"/>'},
    'line-chart': {'label': 'Line chart', 'd': '<path d="M4 4v16h16"/><path d="m7 15 4-5 3 3 5-6"/>'},
    'pie-chart': {'label': 'Pie chart', 'd': '<path d="M12 3a9 9 0 1 0 9 9h-9z"/><path d="M15 3.5A9 9 0 0 1 20.5 9H15z"/>'},
    'gauge': {'label': 'Gauge', 'd': '<path d="M4 17a8 8 0 1 1 16 0"/><path d="m12 17 4-5M12 17h.01"/>'},
    'map': {'label': 'Map', 'd': '<path d="m3 6 6-2 6 2 6-2v14l-6 2-6-2-6 2z"/><path d="M9 4v14M15 6v14"/>'},
    'globe': {'label': 'Globe', 'd': '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.6 3.7 5.6 3.7 9s-1.2 6.4-3.7 9c-2.5-2.6-3.7-5.6-3.7-9S9.5 5.6 12 3"/>'},
    'signal': {'label': 'Signal bars', 'd': '<path d="M5 20v-3M10 20v-7M15 20V9M20 20V4"/>'},
    'target': {'label': 'Target', 'd': '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>'},
    'layers': {'label': 'Layers', 'd': '<path d="m12 3 9 5-9 5-9-5z"/><path d="m3 13 9 5 9-5"/>'},
    'table': {'label': 'Table', 'd': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M3 15h18M9 10v10"/>'},
    'document': {'label': 'Document', 'd': '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/>'},
    'slides': {'label': 'Slides', 'd': '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M12 16v4M8 20h8"/>'},
    'calendar': {'label': 'Calendar', 'd': '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>'},
    'users': {'label': 'People', 'd': '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.6a3.5 3.5 0 0 1 0 6.8M18 14a6 6 0 0 1 3.5 6"/>'},
    'bell': {'label': 'Bell', 'd': '<path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4z"/><path d="M10 21h4"/>'},
    'flag': {'label': 'Flag', 'd': '<path d="M5 21V4M5 4h11l-2 4 2 4H5"/>'},
    'star': {'label': 'Star', 'd': '<path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"/>'},
}

MODULE_ORDER = {module: index for index, (module, _name) in enumerate(MAIN_MODULES)}

# Icons and colours of the administrative and documentation tabs, also shown
# in the Modules menu and the Help navigation.
ADMINISTRATIVE_ICONS: dict[str, dict[str, str]] = {
    'readme': {'d': '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5z"/><path d="M4 20.5A2.5 2.5 0 0 0 6.5 23H20v-5M8 8h8M8 12h6"/>', 'color': '#5A6773'},
    'changelog': {'d': '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>', 'color': '#5A6773'},
    'help': {'d': '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.2a2.6 2.6 0 0 1 5 .9c0 1.7-2.5 2.2-2.5 3.9M12 17.2h.01"/>', 'color': '#5A6773'},
    'app-logs': {'d': '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>', 'color': '#B07A12'},
    'config': {'d': '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>', 'color': '#08736D'},
    'admin': {'d': '<path d="M12 3 5 6v5c0 4.5 3 8 7 10 4-2 7-5.5 7-10V6z"/><path d="m9 12 2 2 4-4"/>', 'color': '#B84343'},
    # A shield with a star, in the darker red of Admin.
    'super-admin': {'d': '<path d="M12 3 5 6v5c0 4.5 3 8 7 10 4-2 7-5.5 7-10V6z"/><path d="m12 8 1.2 2.4 2.6.4-1.9 1.8.5 2.6L12 14l-2.4 1.2.5-2.6-1.9-1.8 2.6-.4z"/>',
                    'color': '#861919'},
}
# The Root Cause Analysis group of the Help, below Main Modules: what is common to every RCA source, then a chapter per RCA
# of the tool, each with its icon in the colour of Non-Qualified Calls, whose calls they explain.
ROOT_CAUSE_HELP_GROUP = 'Root Cause Analysis'
ROOT_CAUSE_HELP_ICONS: dict[str, str] = {
    # A magnifying glass over a branching tree.
    'root-cause-analysis.md': '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m20 20-4.8-4.8M10.5 7.5v3M10.5 10.5l-2.5 2.5M10.5 10.5l2.5 2.5"/>',
    # A list of rules with a check.
    'dt-analyzer-rca.md': '<path d="M9 6h11M9 12h11M9 18h11"/><path d="m3.5 6 1.2 1.2L7 5M3.5 12l1.2 1.2L7 11M3.5 18l1.2 1.2L7 17"/>',
    # A radio wave.
    'radiologs-rca.md': '<path d="M2 12h3l2.5-6 4 12 3-9 2 3H22"/>',
}
ROOT_CAUSE_HELP_COLOR = '#B0234F'
ADMINISTRATIVE_HELP_ICONS = {'app-logs.md': 'app-logs', 'app-config.md': 'config', 'workspace-config.md': 'config',
                             'administrator-config.md': 'admin', 'super-admin.md': 'super-admin'}
# Icons of the General and Reference Help chapters, in the colour of Readme and Changelog.
DOCUMENT_HELP_ICONS: dict[str, str] = {
    # A screen on its stand with a play button.
    'presentations.md': '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M12 16v4M8 20h8M10.5 8.2v4.6l3.8-2.3z"/>',
    'overview.md': '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5h.01"/>',
    'technical-considerations.md': '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M10 10h4v4h-4zM9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
    'configuration.md': '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
    'docker-deployment.md': '<path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="m3 8 9 5 9-5M12 13v8"/>',
    'web-interface.md': '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
    'project-structure.md': '<path d="M4 3v15h7M4 8h7"/><rect x="11" y="5" width="9" height="6" rx="1.5"/><rect x="11" y="15" width="9" height="6" rx="1.5"/>',
    # Two plugs meeting.
    'integration-api.md': '<path d="M9 7V3M15 7V3M7 7h10v4a5 5 0 0 1-10 0zM12 16v5"/>',
    'roadmap.md': '<path d="m9 4-6 2v14l6-2 6 2 6-2V4l-6 2z"/><path d="M9 4v14M15 6v14"/>',
    'benchmarking-providers.md': '<path d="m12 3 9 4.5-9 4.5-9-4.5z"/><path d="m3 12 9 4.5 9-4.5M3 16.5 12 21l9-4.5"/>',
}

STAGE_COLOURS = {'alpha': '#D7263D', 'beta': '#FFD60A', 'new': '#2563EB', 'stable': '#1F8A4C'}

# Stable modules carry no label text: only the modules still in development are labelled.
DEFAULT_MODULE_LABELS: dict[str, dict[str, str]] = {
    'workspace': {'text': '', 'color': STAGE_COLOURS['stable'], 'icon': '', 'icon_color': '#FFFFFF'},
    'datasets-analysis': {'text': '', 'color': STAGE_COLOURS['stable'], 'icon': '', 'icon_color': '#FFFFFF'},
    'network-insights': {'text': 'ALPHA', 'color': STAGE_COLOURS['alpha'], 'icon': '', 'icon_color': '#FFFFFF'},
    'ppt-designer': {'text': '', 'color': STAGE_COLOURS['stable'], 'icon': '', 'icon_color': '#FFFFFF'},
    'scoring': {'text': 'NEW', 'color': STAGE_COLOURS['new'], 'icon': 'star', 'icon_color': '#FFD60A'},
    'non-qualified-calls': {'text': 'ALPHA', 'color': STAGE_COLOURS['alpha'], 'icon': '', 'icon_color': '#FFFFFF'},
    'e2e-analysis': {'text': 'ALPHA', 'color': STAGE_COLOURS['alpha'], 'icon': '', 'icon_color': '#FFFFFF'},
    'reporting': {'text': 'BETA', 'color': STAGE_COLOURS['beta'], 'icon': '', 'icon_color': '#3D2A00'},
    'builders': {'text': 'BETA', 'color': STAGE_COLOURS['beta'], 'icon': '', 'icon_color': '#3D2A00'},
    'ticket-center': {'text': 'NEW', 'color': STAGE_COLOURS['new'], 'icon': '', 'icon_color': '#FFFFFF'},
    'assistant': {'text': 'ALPHA', 'color': STAGE_COLOURS['alpha'], 'icon': 'sparkle', 'icon_color': '#FFFFFF'},
}

# Predefined icons drawn in a 10 x 10 box at the left of the label (x 3–13, y 2–12).
ICONS: dict[str, dict[str, str]] = {
    'star': {'label': 'Star', 'mode': 'fill',
             'd': 'M8.00 2.60 L9.12 5.66 L12.37 5.78 L9.81 7.79 L10.70 10.92 L8.00 9.10 L5.30 10.92 L6.19 7.79 L3.63 5.78 L6.88 5.66Z'},
    'bolt': {'label': 'Lightning bolt', 'mode': 'fill', 'd': 'M9.4 2.4 L4.4 8.1 L7.6 8.1 L6.4 11.8 L11.4 6.0 L8.2 6.0 Z'},
    'check': {'label': 'Check mark', 'mode': 'stroke', 'd': 'M4.0 7.4 L6.7 10.0 L12.0 4.2'},
    'flask': {'label': 'Flask (experimental)', 'mode': 'stroke',
              'd': 'M6.6 3.0 L6.6 6.1 L4.1 10.4 Q3.8 11.3 4.7 11.3 L11.3 11.3 Q12.2 11.3 11.9 10.4 L9.4 6.1 L9.4 3.0 M5.8 3.0 L10.2 3.0'},
    'warning': {'label': 'Warning', 'mode': 'stroke', 'd': 'M8.0 2.9 L12.4 11.1 L3.6 11.1 Z M8.0 6.0 L8.0 8.3 M8.0 9.6 L8.0 9.7'},
    'dot': {'label': 'Dot', 'mode': 'fill', 'd': 'M8.0 4.4 A2.6 2.6 0 1 1 7.99 4.4 Z'},
    'sparkle': {'label': 'Sparkle', 'mode': 'fill', 'd': 'M8 2.4 Q8.7 6.3 12.6 7 Q8.7 7.7 8 11.6 Q7.3 7.7 3.4 7 Q7.3 6.3 8 2.4 Z'},
    'rocket': {'label': 'Rocket', 'mode': 'stroke',
               'd': 'M8 2.6 C10.4 4.2 10.8 7 10 9.6 L6 9.6 C5.2 7 5.6 4.2 8 2.6 Z M6 8.4 L4.4 10.8 L6.2 10.4 M10 8.4 L11.6 10.8 L9.8 10.4 M8 6.1 L8 6.2'},
    'flame': {'label': 'Flame', 'mode': 'fill',
              'd': 'M8 2.4 C9 4.4 11.4 5.6 11.4 8.4 C11.4 10.6 9.8 11.8 8 11.8 C6.2 11.8 4.6 10.6 4.6 8.4 C4.6 6.8 5.6 5.8 6.4 5.2 C6.4 6.6 7 7.4 7.8 7.6 C7.4 5.8 7.6 3.8 8 2.4 Z'},
    'trending': {'label': 'Trending up', 'mode': 'stroke', 'd': 'M3.6 10.4 L6.6 7.4 L8.6 9.2 L12.2 4.8 M9.6 4.6 L12.4 4.6 L12.4 7.4'},
    'heart': {'label': 'Heart', 'mode': 'fill',
              'd': 'M8 11.4 C3.6 8.6 3.4 5.8 4.6 4.4 C5.8 3 7.4 3.6 8 4.8 C8.6 3.6 10.2 3 11.4 4.4 C12.6 5.8 12.4 8.6 8 11.4 Z'},
    'crown': {'label': 'Crown', 'mode': 'fill', 'd': 'M3.6 10.6 L3.4 4.8 L6 7.2 L8 3.6 L10 7.2 L12.6 4.8 L12.4 10.6 Z'},
    'shield': {'label': 'Shield', 'mode': 'stroke', 'd': 'M8 2.6 L12 4 L12 7 C12 9.4 10.2 11 8 11.8 C5.8 11 4 9.4 4 7 L4 4 Z'},
    'lock': {'label': 'Lock', 'mode': 'stroke', 'd': 'M5 6.6 L11 6.6 L11 11.4 L5 11.4 Z M6.4 6.6 L6.4 5 A1.6 1.6 0 0 1 9.6 5 L9.6 6.6'},
    'clock': {'label': 'Clock (coming soon)', 'mode': 'stroke', 'd': 'M8 2.8 A4.2 4.2 0 1 1 7.99 2.8 Z M8 4.6 L8 7.2 L9.8 8.2'},
    'wrench': {'label': 'Wrench (maintenance)', 'mode': 'stroke',
               'd': 'M12 4.6 A2.4 2.4 0 0 1 8.8 6.8 L4.6 11 L3.4 9.8 L7.6 5.6 A2.4 2.4 0 0 1 9.8 2.4 L8.6 3.6 L9 5 L10.4 5.4 Z'},
    'bug': {'label': 'Bug', 'mode': 'stroke',
            'd': 'M6.2 5.4 A1.8 1.8 0 0 1 9.8 5.4 Z M5.6 6.4 L10.4 6.4 L10.4 9 A2.4 2.4 0 0 1 5.6 9 Z M8 6.4 L8 11.4 M5.6 7.6 L3.8 7 M10.4 7.6 L12.2 7 M5.6 9.4 L3.8 10.2 M10.4 9.4 L12.2 10.2'},
    'info': {'label': 'Information', 'mode': 'stroke', 'd': 'M8 2.8 A4.2 4.2 0 1 1 7.99 2.8 Z M8 6.6 L8 9.6 M8 4.8 L8 4.9'},
    'cross': {'label': 'Cross', 'mode': 'stroke', 'd': 'M4.6 3.6 L11.4 10.4 M11.4 3.6 L4.6 10.4'},
}

_COLOUR = re.compile(r'#[0-9A-Fa-f]{6}')


def _colour(value: object, fallback: str) -> str:
    text = str(value or '').strip()
    return text.upper() if _COLOUR.fullmatch(text) else fallback


def _position(value: object, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def normalize_module_labels(raw: object) -> dict[str, dict[str, Any]]:
    """Every main module with a valid tab and label, falling back to the defaults field by field.

    Modules are returned in tab order, and their ``position`` is renumbered from 0.
    """
    stored = raw if isinstance(raw, dict) else {}
    labels = {}
    for index, (module, _name) in enumerate(MAIN_MODULES):
        default = {**DEFAULT_MODULE_LABELS[module], **MODULE_TABS[module]}
        entry = stored.get(module) if isinstance(stored.get(module), dict) else {}
        text = str(entry.get('text', default['text']) or '').strip()[:MAX_LABEL_LENGTH]
        icon = str(entry.get('icon', default['icon']) or '').strip()
        title = str(entry.get('title') or '').strip()[:MAX_TITLE_LENGTH] or default['title']
        short_title = str(entry.get('short_title') or '').strip()[:MAX_SHORT_TITLE_LENGTH]
        tab_icon = str(entry.get('tab_icon', default['tab_icon']) or '').strip()
        labels[module] = {
            'text': text,
            'color': _colour(entry.get('color'), default['color']),
            'icon': icon if icon in ICONS else '',
            'icon_color': _colour(entry.get('icon_color'), default['icon_color']),
            'title': title,
            # A title changed without a short title keeps it on narrow windows too.
            'short_title': short_title or (default['short_title'] if title == default['title'] else title),
            'tab_icon': tab_icon if tab_icon in TAB_ICONS else '',
            'tab_color': _colour(entry.get('tab_color'), default['tab_color']),
            'position': _position(entry.get('position'), index),
        }
    # A module the tool gained after the order was saved (no position of its own) goes right before the module that follows
    # it in the default order, wherever that one was moved (the AI Assistant before Ticket Center).
    keys = {module: float(labels[module]['position']) for module in labels}
    stored_positions = {module for module in labels if isinstance(stored.get(module), dict)
                        and _position(stored[module].get('position'), -1) >= 0}
    if stored_positions:
        modules = [module for module, _name in MAIN_MODULES]
        for index, module in enumerate(modules):
            if module not in stored_positions:
                following = next((other for other in modules[index + 1:] if other in stored_positions), None)
                if following is not None:
                    keys[module] = keys[following] - 0.5
    order = sorted(labels, key=lambda module: (keys[module], MODULE_ORDER[module]))
    return {module: {**labels[module], 'position': position} for position, module in enumerate(order)}


# Interface Settings saved when the Reporting module was called Scheduled Reporting keep that title: it becomes
# Reporting once, and any title chosen afterwards stays.
REPORTING_TITLE_MIGRATION_KEY = 'module_tab_labels_reporting_title_v1'
FORMER_REPORTING_TITLES = frozenset({'scheduled reporting', 'scheduled reporting jobs'})


# Interface Settings and the Non-Qualified Calls profile saved when Ticket Center was called Bugs Report keep that
# name: it becomes Ticket Center once (with its short title and its ticket icon), and any name chosen afterwards stays.
TICKET_CENTER_TITLE_MIGRATION_KEY = 'module_tab_labels_ticket_center_title_v1'
# Interface Settings saved when the short title of the AI Assistant was Assistant keep it: it becomes AI Assistant once,
# and any short title chosen afterwards stays.
ASSISTANT_SHORT_TITLE_MIGRATION_KEY = 'module_tab_labels_assistant_short_title_v1'


def migrate_ticket_center_title(repository: Any) -> bool:
    """Rename a stored Bugs Report title and Bugs short title of the Ticket Center tab, and the Bugs Report of the
    description of the Non-Qualified Calls profile, to Ticket Center; True when something changed."""
    if repository.get_application_state(TICKET_CENTER_TITLE_MIGRATION_KEY) == '1':
        return False
    try:
        stored = json.loads(repository.get_application_state(MODULE_LABELS_STATE_KEY) or '{}')
    except (TypeError, ValueError):
        stored = {}
    entry = stored.get('ticket-center') if isinstance(stored, dict) else None
    changed = False
    if isinstance(entry, dict):
        default = MODULE_TABS['ticket-center']
        for setting, former, current in (('title', 'bugs report', default['title']), ('short_title', 'bugs', default['short_title'])):
            if str(entry.get(setting) or '').strip().casefold() == former:
                entry[setting] = current
                changed = True
        if changed:
            repository.set_application_state(MODULE_LABELS_STATE_KEY, json.dumps(stored, sort_keys=True))
    former = 'Workspace, Non-Qualified Calls, Reporting, Builders & Bugs Report.'
    for profile in repository.list_modules_profiles() if hasattr(repository, 'list_modules_profiles') else []:
        if str(profile.get('description') or '') == former:
            repository.save_modules_profile(profile['id'], profile['name'], former.replace('Bugs Report', 'Ticket Center'),
                                            profile['modules'])
            changed = True
    repository.set_application_state(TICKET_CENTER_TITLE_MIGRATION_KEY, '1')
    return changed


def migrate_reporting_title(repository: Any) -> bool:
    """Rename a stored Scheduled Reporting title of the Reporting tab to Reporting; True when it changed."""
    if repository.get_application_state(REPORTING_TITLE_MIGRATION_KEY) == '1':
        return False
    try:
        stored = json.loads(repository.get_application_state(MODULE_LABELS_STATE_KEY) or '{}')
    except (TypeError, ValueError):
        stored = {}
    entry = stored.get('reporting') if isinstance(stored, dict) else None
    changed = isinstance(entry, dict) and str(entry.get('title') or '').strip().casefold() in FORMER_REPORTING_TITLES
    if changed:
        entry['title'] = MODULE_TABS['reporting']['title']
        if str(entry.get('short_title') or '').strip().casefold() in FORMER_REPORTING_TITLES:
            entry['short_title'] = MODULE_TABS['reporting']['short_title']
        repository.set_application_state(MODULE_LABELS_STATE_KEY, json.dumps(stored, sort_keys=True))
    # The Non-Qualified Calls profile of a deployment started before keeps the description it was created with.
    former = 'Workspace, Non-Qualified Calls, Scheduled Reporting, Builders & Bugs Report.'
    for profile in repository.list_modules_profiles() if hasattr(repository, 'list_modules_profiles') else []:
        if str(profile.get('description') or '') == former:
            repository.save_modules_profile(profile['id'], profile['name'], former.replace('Scheduled Reporting', 'Reporting'),
                                            profile['modules'])
            changed = True
    repository.set_application_state(REPORTING_TITLE_MIGRATION_KEY, '1')
    return changed


def migrate_assistant_short_title(repository: Any) -> bool:
    """Rename a stored Assistant short title of the AI Assistant tab to AI Assistant; True when it changed."""
    if repository.get_application_state(ASSISTANT_SHORT_TITLE_MIGRATION_KEY) == '1':
        return False
    try:
        stored = json.loads(repository.get_application_state(MODULE_LABELS_STATE_KEY) or '{}')
    except (TypeError, ValueError):
        stored = {}
    entry = stored.get('assistant') if isinstance(stored, dict) else None
    changed = isinstance(entry, dict) and str(entry.get('short_title') or '').strip().casefold() == 'assistant'
    if changed:
        entry['short_title'] = MODULE_TABS['assistant']['short_title']
        repository.set_application_state(MODULE_LABELS_STATE_KEY, json.dumps(stored, sort_keys=True))
    repository.set_application_state(ASSISTANT_SHORT_TITLE_MIGRATION_KEY, '1')
    return changed


def load_module_labels(repository: Any) -> dict[str, dict[str, str]]:
    try:
        return normalize_module_labels(json.loads(repository.get_application_state(MODULE_LABELS_STATE_KEY) or '{}'))
    except (TypeError, ValueError):
        return normalize_module_labels({})


# The icons of the entries of the tab menus (the inner markup of a 24x24 stroked SVG).
SECTION_ICONS: dict[str, str] = {
    'sparkle': '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/><path d="M19 15l.7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7z"/>',
    'select': '<path d="m4 7 2 2 3-3M4 15l2 2 3-3M12 8h8M12 16h8"/>',
    'upload': '<path d="M12 15V4m0 0-4 4m4-4 4 4"/><path d="M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/>',
    'table': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M3 15h18M9 4v16"/>',
    'function': '<path d="M14 4h-1a3 3 0 0 0-3 3v10a3 3 0 0 1-3 3H6M7 11h7"/><path d="m15 13 5 5m0-5-5 5"/>',
    'summary': '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V3h6v1M9 10h6M9 14h6M9 18h4"/>',
    'chart': '<path d="M4 20V4M4 20h16"/><path d="M8 16v-4M12 16V8M16 16v-6"/>',
    'gauge': '<path d="M4 16a8 8 0 1 1 16 0"/><path d="m12 16 4-5"/><circle cx="12" cy="16" r="1.2"/>',
    # Two queues of calls moving on (the Voice and Data queues of the NQ Prioritization), and rules in their order.
    'queues': '<path d="M3 5h4v4H3zM9 5h4v4H9zM3 15h4v4H3zM9 15h4v4H9z"/><path d="M15 7h6m-2-2 2 2-2 2M15 17h6m-2-2 2 2-2 2"/>',
    # Failures grouped in a ring (the hotspots, time-window and clustered issues of the NQ Prioritization).
    'hotspots': '<circle cx="8" cy="9" r="2"/><circle cx="15.5" cy="8" r="2"/><circle cx="12" cy="15" r="2"/><path d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z" stroke-dasharray="3 2.5"/>',
    'rules': '<path d="M3 4h4v4H3zM3 10h4v4H3zM3 16h4v4H3z"/><path d="M10 6h11M10 12h8M10 18h5"/>',
    'jobs': '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    'map': '<path d="m3 6 6-2 6 2 6-2v14l-6 2-6-2-6 2z"/><path d="M9 4v14M15 6v14"/>',
    'antenna': '<path d="M12 10v11M8 21h8"/><circle cx="12" cy="8" r="2"/><path d="M7.5 3.5a6.5 6.5 0 0 0 0 9M16.5 3.5a6.5 6.5 0 0 1 0 9"/>',
    'pin': '<path d="M12 21s-6-5.3-6-10a6 6 0 0 1 12 0c0 4.7-6 10-6 10z"/><circle cx="12" cy="11" r="2"/>',
    'spectrum': '<path d="M3 12c1.5-4 3-4 4.5 0s3 4 4.5 0 3-4 4.5 0 3 4 4.5 0"/>',
    'filter': '<path d="M4 5h16l-6 7.5V19l-4 1.5v-8z"/>',
    'trend': '<path d="M4 18 9 12l4 3 7-8"/><path d="M15 7h5v5"/>',
    # GAP Analysis: the difference between a taller and a shorter bar.
    'gap': '<path d="M2 21h20"/><path d="M3 21V5h4v16"/><path d="M17 21v-9h4v9"/><path d="M7 5h3.5M13.5 12H17"/>'
           '<path d="M12 5.5v6"/><path d="m10 7.5 2-2 2 2"/><path d="m10 9.5 2 2 2-2"/>',
    'search': '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
    'phone': '<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2"/>',
    'user-plus': '<circle cx="9" cy="8" r="3.5"/><path d="M3 20a6 6 0 0 1 12 0M18 8v6M15 11h6"/>',
    'users': '<circle cx="9" cy="8" r="3.5"/><path d="M3 20a6 6 0 0 1 12 0"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7M18 14a6 6 0 0 1 3 6"/>',
    'lock': '<rect x="5" y="10" width="14" height="10" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
    'toggle': '<rect x="3" y="7" width="18" height="10" rx="5"/><circle cx="16" cy="12" r="3"/>',
    'sliders': '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
    'transfer': '<path d="M4 8h14m0 0-3.5-3.5M18 8l-3.5 3.5M20 16H6m0 0 3.5-3.5M6 16l3.5 3.5"/>',
    'database': '<ellipse cx="12" cy="5.5" rx="7" ry="2.5"/><path d="M5 5.5v13c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5v-13M5 12c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5"/>',
    'activity': '<path d="M3 12h4l2.5-6 5 12 2.5-6h4"/>',
    'log': '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5M10 12h6M10 16h6"/>',
    'book': '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 21V5M8 7h7"/>',
    'tag': '<path d="M3 12V4h8l10 10-8 8z"/><circle cx="7.5" cy="8" r="1.3"/>',
    'code': '<path d="m8 8-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14"/>',
    'bookmark': '<path d="M6 3h12v18l-6-4-6 4z"/>',
    'eye': '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
    'key': '<circle cx="8" cy="15" r="4"/><path d="m11 12 9-9M17 6l3 3M14.5 8.5l2 2"/>',
    'presentation': '<rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M12 16v4M8 20h8M7 12l3-3 2 2 4-4"/>',
    'home': '<path d="m3 11 9-7 9 7"/><path d="M5 10v10h14V10M10 20v-5h4v5"/>',
    'cities': '<path d="M3 21h18M5 21V9l5-3v15M10 21V4l9 4v13M13 9h3M13 13h3M13 17h3"/>',
    'link': '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    'mail': '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3.5 6.5 8.5 6.5 8.5-6.5"/>',
    'folder': '<path d="M3 7.5A2.5 2.5 0 0 1 5.5 5H9l2 2h7.5A2.5 2.5 0 0 1 21 9.5v7a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 16.5z"/>',
    'info': '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5h.01"/>',
    'bell': '<path d="M6 16v-5a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/>',
    'ticket': '<path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h15A1.5 1.5 0 0 1 21 7.5V10a2 2 0 0 0 0 4v2.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 16.5V14a2 2 0 0 0 0-4z"/><path d="M15 6.5v2M15 11v2M15 15.5v2"/>',
    'bug': '<path d="M9 7.5a3 3 0 0 1 6 0z"/><rect x="7" y="7.5" width="10" height="12" rx="5"/><path d="M12 11v8.5M7 12H3.5M20.5 12H17M7.6 16.5 4.5 18.5M16.4 16.5l3.1 2"/>',
    'ban': '<circle cx="12" cy="12" r="9"/><path d="m5.6 5.6 12.8 12.8"/>',
}

# The sections each module lists below its tab: the heading of the panel (its anchor, see section_anchor),
# the name in the menu and its icon, plus the parts of the section (anchor, name and icon) listed beside it on hover.
# Builders lists them for each builder; App Logs and Admin are administrative tabs. None draws a line between them.
MODULE_SECTIONS: dict[str, list[tuple[Any, ...] | None]] = {
    'workspace': [('Select Workspace', 'Workspaces Management', 'folder'), ('Data Ingestion', 'Data Ingestion', 'upload'),
                  ('Datasets', 'Datasets', 'table')],
    'datasets-analysis': [('Select CDR to Analyze', 'Select CDR', 'select'), ('Dataset Summary', 'Dataset Summary', 'summary'),
                          ('Charts and Scorecards', 'Charts and Scorecards', 'chart'),
                          ('Processed Metrics', 'Processed Metrics', 'gauge')],
    'ppt-designer': [('PPT Designs', 'PPT Designs', 'presentation'),
                       ('PPT Generation Jobs', 'PPT Generation Jobs', 'jobs'),
                       ('Charts Panel', 'Charts Panel', 'chart')],
    'scoring': [('Scoring & GAP Analysis', 'Scoring & GAP Analysis', 'chart', [
                    ('scoring-results-summary', 'Summary', 'summary'), ('scoring-results-charts', 'Scoring Charts', 'chart'),
                    ('scoring-results-tables', 'Scoring Tables', 'table'), ('scoring-results-gap', 'GAP Analysis', 'gap'),
                    ('scoring-results-points-lost', 'Points Lost', 'map'),
                    # (The optional steps last, in the order they are configured.)
                    ('scoring-results-geographical-areas', 'Country Areas', 'pin'),
                    ('scoring-results-trends', 'Scoring Trends', 'activity'), ('scoring-results-nns', 'NNS Break-down', 'table'),
                    ('scoring-results-core-nodes', 'GAP by Core Node', 'gap'),
                    ('scoring-results-node-impact', 'Node Impact', 'gap'),
                    ('scoring-results-methodology-impact', 'Methodology Impact', 'sliders')]),
                ('Excluded Calls', 'Excluded Calls', 'ban'),
                ('Manage Favourites', 'Favourite Scorings', 'filter')],
    # In the order of the page (templates/network_insights.html): its category panels, each with its panels as parts.
    'network-insights': [('Launch Analysis', 'Launch Analysis', 'select'),
                         ('Summary', 'Summary', 'summary', [
                             ('section-overview', 'Overview', 'summary'), ('section-key-findings', 'Key Findings', 'chart')]),
                         ('Radio Performance', 'Radio Performance', 'activity', [
                             ('section-coverage-interference-maps', 'Coverage & Interference Maps', 'map'),
                             ('section-rf-quality', 'RF Quality', 'activity'),
                             ('section-latency-interactivity', 'Latency & Interactivity', 'gauge'),
                             ('section-serving-cells', 'Serving Cells', 'link'), ('section-5g-availability', '5G Availability', 'gauge')]),
                         ('Network & Spectrum', 'Network & Spectrum', 'antenna', [
                             ('section-network-snapshot', 'Network Snapshot', 'database'),
                             ('section-network-deployment', 'Network Deployment', 'antenna'),
                             ('section-cluster-sites-density', 'Cluster Sites Density', 'pin'), ('section-spectrum', 'Spectrum', 'spectrum')])],
    'non-qualified-calls': [('Filters', 'Filters', 'filter'),
                            ('NQ Hotspots, Clustered & Time-Window Issues', 'NQ Hotspots, Clustered & Time-Window Issues', 'hotspots'),
                            ('NQ Prioritization & Queues', 'NQ Prioritization & Queues', 'queues'),
                            ('NQ Maps', 'NQ Maps', 'map'),
                            ('NQ Calls', 'NQ Calls', 'phone'), ('Summary', 'Summary', 'summary'),
                            ('NQ Rate by Campaign and Operator', 'NQ Rate by Campaign and Operator', 'chart'),
                            ('Failures by Type, Technology & Serving Cell', 'Failures by Type, Technology & Serving Cell', 'antenna'),
                            ('Root Cause Sources', 'Root Cause Sources', 'database'),
                            ('Root Cause Analysis', 'Root Cause Analysis', 'search'),
                            ('Lifecycle & Phases', 'Lifecycle & Phases', 'activity'), ('Progress View', 'Progress View', 'trend'),
                            # Not a panel: the page opens its menu, and its options their dialogs (non_qualified_calls.js).
                            None, ('NQ Analysis Configuration', 'NQ Analysis Configuration', 'sliders', [
                                ('prioritization-rules', 'Prioritization Rules', 'rules'),
                                ('fields-and-sections', 'Fields & Sections', 'tag'),
                                ('statuses-and-teams', 'Statuses & Teams', 'users'),
                                ('analysts-and-reviewers', 'Analysts & Reviewers', 'toggle'),
                                ('status-rules', 'Status Rules', 'function'),
                                ('root-cause-catalog', 'Root Cause Catalog', 'book'),
                                ('dta-rca-rules', 'DT Analyzer RCA Rules', 'function'), ('map-levels', 'Map Levels', 'map'),
                                ('new-routes-settings', 'New Routes Settings', 'map'), None,
                                ('import-ericsson-rca-results', 'Import RadioLogs RCA Results', 'upload'),
                                ('import-previous-nq-analyses', 'Import Previous NQ Analyses', 'upload'),
                                ('link-analysts-to-accounts', 'Link Analysts to Accounts', 'user-plus')])],
    # The tabs of the header of Ticket Center, in their order.
    'ticket-center': [('New Ticket', 'New Ticket', 'ticket'), ('All Tickets', 'All Tickets', 'table'), ('Dashboard', 'Dashboard', 'summary'),
                      ('Statistics', 'Statistics', 'chart'), ('Time Spent', 'Time Spent', 'gauge')],
    'chart-builder': [('Interactive Preview', 'Interactive Preview', 'eye')],
    'query-builder': [('Selected CDR tables', 'Query editor', 'code'), ('Saved queries', 'Saved queries', 'bookmark'),
                      ('Query output', 'Results', 'table')],
    'app-logs': [('App Events', 'App Events', 'activity'), ('Execution Log', 'Execution Log', 'log')],
    'admin': [('Import / Export / Transfer', 'Import / Export / Transfer', 'transfer'),
              ('Email Delivery', 'Email Delivery', 'mail'), ('Datasets Management', 'Datasets Management', 'table')],
    'super-admin': [('Users', 'Users', 'users'), ('Modules Profiles', 'Modules Profiles', 'toggle'),
                    ('Workspace Groups', 'Workspace Groups', 'folder'), ('Interface Settings', 'Interface Settings', 'sliders'),
                    ('Presentations', 'Presentations', 'presentation'), ('AI Comment Writers', 'AI Comment Writers', 'sparkle'),
                    ('Workspace / Customer Servers', 'Workspace / Customer Servers', 'users'), ('Integration API', 'Integration API', 'link'),
                    ('Database Management', 'Database Management', 'database'), ('Alarms', 'Alarms', 'bell'),
                    ('Sign-in Security', 'Sign-in Security', 'key'),
                    ('User Feedback', 'User Feedback', 'chart')],
}


def section_anchor(heading: str) -> str:
    """The anchor of a panel of a page from its heading, as the pages resolve it (app.js, openMappingHashTarget)."""
    return 'section-' + re.sub(r'[^a-z0-9]+', '-', str(heading).casefold()).strip('-')


def section_links(href: str, module: str) -> list[tuple[str, str, str, list[tuple[str, str, str] | None]] | None]:
    """The links (address, name, icon and the links of its parts) of the sections of a module page, None for a line
    (also between parts)."""
    return [None if entry is None else
            (f'{href}#{section_anchor(entry[0])}', entry[1], SECTION_ICONS[entry[2]],
             [part and (f'{href}#{part[0]}', part[1], SECTION_ICONS[part[2]]) for part in (entry[3] if len(entry) > 3 else [])])
            for entry in MODULE_SECTIONS.get(module, [])]


def module_tabs(labels: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The main tabs in their order, with what the navigation draws for each one."""
    tabs = []
    for module, label in labels.items():
        default = MODULE_TABS[module]
        custom_colour = label['tab_color'] != default['tab_color']
        tabs.append({
            'key': module, 'css': default['css'], 'href': default['href'], 'needs_workspace': default.get('needs_workspace', True),
            'title': label['title'], 'short_title': label['short_title'],
            'nav_title': default['nav_title'] if label['title'] == default['title'] else label['title'],
            'icon_path': TAB_ICONS[label['tab_icon']]['d'] if label['tab_icon'] else '',
            'tab_color': label['tab_color'],
            # A colour other than the module palette replaces its accent and selected gradient.
            'colour_style': f"--tab-accent: {label['tab_color']}" if custom_colour else '',
            'sections': section_links(default['href'], module),
        })
    return tabs


def ordered_help_documents(documents: tuple[str, ...] | list[str], labels: dict[str, dict[str, Any]]) -> list[str]:
    """Help navigation with the chapters of the main modules in tab order."""
    chapters = [document for module in labels for document in MODULE_TABS[module]['docs']]
    moved = set(chapters)
    ordered = [document for document in documents if document not in moved]
    first = next((index for index, document in enumerate(documents) if document in moved), len(documents))
    start = len([document for document in documents[:first] if document not in moved])
    return ordered[:start] + [document for document in chapters if document in documents] + ordered[start:]


def help_chapter_icons(labels: dict[str, dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Icon and colour of each Help chapter: its module tab, or a document icon for General and Reference."""
    icons = {document: {'icon': icon, 'icon_color': ADMINISTRATIVE_ICONS['readme']['color']}
             for document, icon in DOCUMENT_HELP_ICONS.items()}
    icons |= {document: {'icon': ADMINISTRATIVE_ICONS[icon]['d'], 'icon_color': ADMINISTRATIVE_ICONS[icon]['color']}
              for document, icon in ADMINISTRATIVE_HELP_ICONS.items()}
    icons |= {document: {'icon': TAB_ICONS[label['tab_icon']]['d'], 'icon_color': label['tab_color']}
              for module, label in labels.items() if label['tab_icon'] for document in MODULE_TABS[module]['docs']}
    return icons | {document: {'icon': path, 'icon_color': ROOT_CAUSE_HELP_COLOR} for document, path in ROOT_CAUSE_HELP_ICONS.items()}


def renamed_help_chapters(labels: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Help chapters of renamed modules, with the title they take in the Help navigation."""
    return {MODULE_TABS[module]['docs'][0]: label['title'] for module, label in labels.items()
            if label['title'] != MODULE_TABS[module]['title'] and len(MODULE_TABS[module]['docs']) == 1}


def rename_modules_in_help(content: str, document: str, labels: dict[str, dict[str, Any]]) -> str:
    """Help text with renamed modules under their new title.

    The chapter of a renamed module takes the new title as its heading, and every
    document names the module with its new title outside section headings, which
    links reach by their anchor. Titles of one word (Workspace, Reporting,
    Builders) are also ordinary words of the Help, so the Help marks the
    mentions of those modules as a link to their chapter or in bold
    (``[Reporting](reporting.md)`` or ``**Reporting**``) and only those change.
    """
    for module, label in labels.items():
        default = MODULE_TABS[module]['title']
        if label['title'] == default:
            continue
        if document in MODULE_TABS[module]['docs'] and len(MODULE_TABS[module]['docs']) == 1:
            content = re.sub(r'\A(\s*#\s+).*', lambda match: match.group(1) + label['title'], content, count=1)
        names = '|'.join(re.escape(name) for name in dict.fromkeys([default, MODULE_TABS[module]['nav_title']]))
        for document_name in MODULE_TABS[module]['docs']:
            content = re.sub(rf'\[(?:{names})\]\({re.escape(document_name)}', lambda _match: f"[{label['title']}]({document_name}", content)
        content = re.sub(rf'\*\*(?:{names})\*\*', lambda _match: f"**{label['title']}**", content)
        if ' ' in default:
            # Section headings keep their name: links point at them by their anchor.
            pattern = re.compile(rf'(?<![\w/-]){re.escape(default)}(?![\w-])')
            content = '\n'.join(line if line.lstrip().startswith('#') else pattern.sub(lambda _match: label['title'], line)
                                 for line in content.split('\n'))
    return content


def _ink(colour: str) -> str:
    """White text on colours where it reads well (contrast of at least 3:1), dark text on light colours."""
    red, green, blue = (int(colour[index:index + 2], 16) / 255 for index in (1, 3, 5))
    linear = [value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4 for value in (red, green, blue)]
    luminance = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    return '#FFFFFF' if 1.05 / (luminance + 0.05) >= 3 else '#2B2100'


def module_label_badges(labels: dict[str, dict[str, str]]) -> dict[str, dict[str, Any]]:
    """What each module tab draws: text, colours, icon and width in label units (14 units high)."""
    badges = {}
    for module, label in labels.items():
        if not label['text']:
            continue
        icon = ICONS.get(label['icon'])
        # The icon spans x 3–13; the text starts after a small gap.
        text_start = 16 if icon else 4
        width = text_start + round(6.2 * len(label['text'])) + 4
        badges[module] = {
            **label,
            'ink': _ink(label['color']),
            'width': width,
            'text_x': (text_start + width - 4) / 2,
            'icon_path': icon['d'] if icon else '',
            'icon_mode': icon['mode'] if icon else '',
        }
    return badges
