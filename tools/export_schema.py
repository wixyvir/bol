"""Export the WebSocket protocol (Pydantic models) to JSON Schema for the client.

``npm run gen:protocol`` in ``client/`` runs this, then turns the schema into TypeScript.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pydantic import BaseModel

from bol.net.protocol import PROTOCOL_VERSION, ClientMessage, ServerMessage

DEFAULT_OUT = Path(__file__).resolve().parents[1] / "client" / "src" / "protocol" / "schema.json"


class Protocol(BaseModel):
    """Root wrapper so both message unions land in one schema."""

    client: ClientMessage
    server: ServerMessage


def _for_typescript(node: object, keep_title: bool = False) -> None:
    """Adapt the schema to what json-schema-to-typescript handles well.

    * 2020-12 ``prefixItems`` tuples become draft-07 ``items`` arrays (otherwise ``unknown[]``).
    * Field titles are dropped so fields are typed inline instead of as ``Type1``, ``Type2``...
      Model titles (direct children of ``$defs``) are kept: they name the interfaces.
    """
    if isinstance(node, dict):
        if "prefixItems" in node:
            node["items"] = node.pop("prefixItems")
            node["additionalItems"] = False
        else:
            node.pop("maxItems", None)  # or a list becomes a union of tuples, one per length
        if not keep_title:
            node.pop("title", None)
        for key, value in node.items():
            if key == "$defs" and isinstance(value, dict):
                for model in value.values():
                    _for_typescript(model, keep_title=True)
            else:
                _for_typescript(value)
    elif isinstance(node, list):
        for value in node:
            _for_typescript(value)


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    schema = Protocol.model_json_schema(mode="serialization")
    _for_typescript(schema, keep_title=True)
    schema["description"] = f"BOL WebSocket protocol v{PROTOCOL_VERSION}. Generated, do not edit."
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(schema, indent=2) + "\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
