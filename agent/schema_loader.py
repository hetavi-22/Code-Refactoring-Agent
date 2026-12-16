# Turn API contract into structured list of "type -> field -> underlying data type"

import os
from dataclasses import dataclass, field

from graphql import (
    GraphQLList,
    GraphQLNonNull,
    GraphQLObjectType,
    GraphQLSchema,
    build_schema,
)

@dataclass
class SchemaField:
    name: str
    type_name: str
    is_list: bool = False
    is_required: bool = False

@dataclass
class SchemaTypeInfo:
    type_name: str
    fields: list[SchemaField] = field(default_factory=list)

def load_graphql_schema(schema_path: str) -> GraphQLSchema:
    """Reads the .graphql SDL file and parses it into a schema object."""
    with open(schema_path, "r") as f:
        sdl_text = f.read()
    return build_schema(sdl_text)

def _unwrap_type(gql_type) -> tuple[object, bool, bool]:

    is_required = False
    is_list = False
    current = gql_type

    while isinstance(current, (GraphQLNonNull, GraphQLList)):
        if isinstance(current, GraphQLNonNull):
            is_required = True
            current = current.of_type
        else:
            is_list = True
            current = current.of_type

    return current, is_required, is_list

def extract_object_types(schema: GraphQLSchema) -> list[SchemaTypeInfo]:

    results: list[SchemaTypeInfo] = []

    for type_name, type_def in schema.type_map.items():
        if type_name.startswith("__"):
            continue
        if not isinstance(type_def, GraphQLObjectType):
            continue

        type_info = SchemaTypeInfo(type_name=type_name)
        for field_name, field_def in type_def.fields.items():
            underlying, is_required, is_list = _unwrap_type(field_def.type)
            type_info.fields.append(
                SchemaField(
                    name=field_name,
                    type_name=underlying.name,
                    is_list=is_list,
                    is_required=is_required,
                )
            )
        results.append(type_info)

    return results

if __name__ == "__main__":
    schema_path = os.path.join(
        os.path.dirname(__file__), "..", "api_contract", "schema.graphql"
    )
    schema = load_graphql_schema(schema_path)
    types = extract_object_types(schema)

    for t in types:
        print(f"type {t.type_name}:")
        for f_ in t.fields:
            type_repr = f_.type_name
            if f_.is_list:
                type_repr = f"[{type_repr}]"
            if f_.is_required:
                type_repr += "!"
            print(f"  {f_.name}: {type_repr}")