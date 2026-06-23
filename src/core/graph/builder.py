from langgraph.graph import END, START, StateGraph

from .nodes import (
    node_categorize_purchase_items,
    node_confirm_receipt_pattern,
    node_describe_receipt_structure,
    node_audio_to_text,
    node_extract_receipt_parts,
    node_feedback_replay_router,
    node_find_receipt_pattern,
    node_img_to_text,
    node_initial_analysis,
    node_input,
    node_normalize_product_names,
    node_parse_hitl_feedback,
    node_save_receipt_pattern,
    route_after_categorize_purchase_items,
    route_after_confirm_receipt_pattern,
    route_after_extract_receipt_parts,
    route_after_feedback_replay_router,
    route_after_find_receipt_pattern,
    route_after_input,
    route_after_initial_analysis,
    route_after_normalize_product_names,
)
from .state import AgentState


def build_graph():
    builder = StateGraph(AgentState)
    builder.add_node("input", node_input)
    builder.add_node("img_to_text", node_img_to_text)
    builder.add_node("audio_to_text", node_audio_to_text)
    builder.add_node("initial_analysis", node_initial_analysis)
    builder.add_node("find_receipt_pattern", node_find_receipt_pattern)
    builder.add_node("describe_receipt_structure", node_describe_receipt_structure)
    builder.add_node("extract_receipt_parts", node_extract_receipt_parts)
    builder.add_node("normalize_product_names", node_normalize_product_names)
    builder.add_node("categorize_purchase_items", node_categorize_purchase_items)
    builder.add_node("confirm_receipt_pattern", node_confirm_receipt_pattern)
    builder.add_node("parse_hitl_feedback", node_parse_hitl_feedback)
    builder.add_node("feedback_replay_router", node_feedback_replay_router)
    builder.add_node("save_receipt_pattern", node_save_receipt_pattern)

    builder.add_edge(START, "input")
    builder.add_conditional_edges(
        "input",
        route_after_input,
        {
            "text": "initial_analysis",
            "image": "img_to_text",
            "audio": "audio_to_text",
        },
    )
    builder.add_edge("img_to_text", "initial_analysis")
    builder.add_edge("audio_to_text", "initial_analysis")
    builder.add_conditional_edges(
        "initial_analysis",
        route_after_initial_analysis,
        {
            "find_receipt_pattern": "find_receipt_pattern",
            "end": END,
        },
    )
    builder.add_conditional_edges(
        "find_receipt_pattern",
        route_after_find_receipt_pattern,
        {
            "extract_receipt_parts": "extract_receipt_parts",
            "describe_receipt_structure": "describe_receipt_structure",
        },
    )
    builder.add_edge("describe_receipt_structure", "extract_receipt_parts")
    builder.add_conditional_edges(
        "extract_receipt_parts",
        route_after_extract_receipt_parts,
        {
            "normalize_product_names": "normalize_product_names",
            "feedback_replay_router": "feedback_replay_router",
        },
    )
    builder.add_conditional_edges(
        "normalize_product_names",
        route_after_normalize_product_names,
        {
            "categorize_purchase_items": "categorize_purchase_items",
            "feedback_replay_router": "feedback_replay_router",
        },
    )
    builder.add_conditional_edges(
        "categorize_purchase_items",
        route_after_categorize_purchase_items,
        {
            "confirm_receipt_pattern": "confirm_receipt_pattern",
            "feedback_replay_router": "feedback_replay_router",
        },
    )
    builder.add_conditional_edges(
        "confirm_receipt_pattern",
        route_after_confirm_receipt_pattern,
        {
            "save_receipt_pattern": "save_receipt_pattern",
            "parse_hitl_feedback": "parse_hitl_feedback",
        },
    )
    builder.add_edge("parse_hitl_feedback", "feedback_replay_router")
    builder.add_conditional_edges(
        "feedback_replay_router",
        route_after_feedback_replay_router,
        {
            "confirm_receipt_pattern": "confirm_receipt_pattern",
            "describe_receipt_structure": "describe_receipt_structure",
            "normalize_product_names": "normalize_product_names",
            "categorize_purchase_items": "categorize_purchase_items",
        },
    )
    builder.add_edge("save_receipt_pattern", END)

    return builder
