"""vulture whitelist — names used dynamically, not dead code.

Every entry is a framework-registered or contract-consumed name:
typer CLI commands are registered by decorator, MCP handlers by the
Server decorators, dataclass fields are consumed through the Finding
contract, and test fixtures' attributes are asserted against. Vulture
cannot see those use sites; this file is its documented mechanism.

Regenerate with: polycheck run . --tool vulture
"""

_ = None  # the whitelist idiom references names as attributes of _


# typer CLI commands (registered via @app.command decorators)
_.main_callback
_.verify_tools_cmd
_.explain
_.init_cmd
_.detected
_.show_prompt
_.doctor
_.install_cmd
_.main

# detect.Language dataclass field (consumed by the reporter)
_.display

# Finding / Tool contract fields (serialized by the reporters)
_.FORMAT
_.fix_command

# MCP server handlers (registered via @server decorators)
_._list_tools
_._call_tool
_._list_resources
_._read_resource

# test fixture attributes (asserted against in the tests themselves)
_.size
_.total
_.status_code

# module-level pytest marker variable (consumed by pytest itself)
pytestmark
