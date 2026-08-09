from collections import defaultdict, deque

from models.document_entities import Diagram
from utils.arabic_text import normalize_arabic


_START_NAMES = {"start", "begin", "البداية", "بداية"}
_END_NAMES = {"end", "finish", "النهاية", "نهاية"}


def validate_workflow(diagram: Diagram) -> dict:
    nodes = {_clean(node) for node in diagram.nodes if _clean(node)}
    edges = [
        (_clean(edge.source), _clean(edge.target))
        for edge in diagram.edges
    ]

    invalid_endpoints = sorted(
        {
            endpoint
            for edge in edges
            for endpoint in edge
            if endpoint not in nodes
        }
    )
    edges_reference_known_nodes = not invalid_endpoints

    valid_edges = [
        (source, target)
        for source, target in edges
        if source in nodes and target in nodes
    ]
    all_connected = (
        edges_reference_known_nodes
        and _all_nodes_connected(nodes, valid_edges)
    )
    has_start_to_end_path = _has_start_to_end_path(nodes, valid_edges)
    invalid_cycles = _find_closed_cycles(nodes, valid_edges)
    no_invalid_cycles = not invalid_cycles

    checks = (
        edges_reference_known_nodes,
        all_connected,
        has_start_to_end_path,
        no_invalid_cycles,
    )

    return {
        "edges_reference_known_nodes": edges_reference_known_nodes,
        "all_connected": all_connected,
        "has_start_to_end_path": has_start_to_end_path,
        "no_invalid_cycles": no_invalid_cycles,
        "invalid_edge_endpoints": invalid_endpoints,
        "invalid_cycles": invalid_cycles,
        "validation_score": sum(checks) / len(checks),
    }


def _clean(value: object) -> str:
    return str(value).strip()


def _normalized(value: str) -> str:
    return normalize_arabic(value).strip().casefold()


def _all_nodes_connected(
    nodes: set[str],
    edges: list[tuple[str, str]],
) -> bool:
    if not nodes:
        return True
    if len(nodes) == 1:
        return True

    adjacency = defaultdict(set)
    for source, target in edges:
        adjacency[source].add(target)
        adjacency[target].add(source)

    visited = set()
    pending = [next(iter(nodes))]

    while pending:
        node = pending.pop()
        if node in visited:
            continue
        visited.add(node)
        pending.extend(adjacency[node] - visited)

    return visited == nodes


def _has_start_to_end_path(
    nodes: set[str],
    edges: list[tuple[str, str]],
) -> bool:
    incoming = defaultdict(set)
    outgoing = defaultdict(set)
    for source, target in edges:
        outgoing[source].add(target)
        incoming[target].add(source)

    starts = {
        node for node in nodes if _normalized(node) in _normalized_names(_START_NAMES)
    }
    ends = {
        node for node in nodes if _normalized(node) in _normalized_names(_END_NAMES)
    }

    if not starts:
        starts = {node for node in nodes if not incoming[node]}
    if not ends:
        ends = {node for node in nodes if not outgoing[node]}

    if not starts or not ends:
        return False

    pending = deque(starts)
    visited = set(starts)

    while pending:
        node = pending.popleft()
        if node in ends:
            return True
        for target in outgoing[node] - visited:
            visited.add(target)
            pending.append(target)

    return False


def _normalized_names(names: set[str]) -> set[str]:
    return {_normalized(name) for name in names}


def _find_closed_cycles(
    nodes: set[str],
    edges: list[tuple[str, str]],
) -> list[list[str]]:
    adjacency = defaultdict(set)
    for source, target in edges:
        adjacency[source].add(target)

    components = _strongly_connected_components(nodes, adjacency)
    invalid_cycles = []

    for component in components:
        has_cycle = len(component) > 1 or any(
            node in adjacency[node] for node in component
        )
        has_exit = any(
            target not in component
            for node in component
            for target in adjacency[node]
        )
        if has_cycle and not has_exit:
            invalid_cycles.append(sorted(component))

    return invalid_cycles


def _strongly_connected_components(
    nodes: set[str],
    adjacency: dict[str, set[str]],
) -> list[set[str]]:
    index = 0
    indices = {}
    lowlinks = {}
    stack = []
    on_stack = set()
    components = []

    def visit(node: str) -> None:
        nonlocal index
        indices[node] = index
        lowlinks[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)

        for target in adjacency[node]:
            if target not in indices:
                visit(target)
                lowlinks[node] = min(lowlinks[node], lowlinks[target])
            elif target in on_stack:
                lowlinks[node] = min(lowlinks[node], indices[target])

        if lowlinks[node] != indices[node]:
            return

        component = set()
        while True:
            member = stack.pop()
            on_stack.remove(member)
            component.add(member)
            if member == node:
                break
        components.append(component)

    for node in nodes:
        if node not in indices:
            visit(node)

    return components
