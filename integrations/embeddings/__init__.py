"""Optional host-side adapters. Importing the core does not import these."""
from .openai_embedder import EmbeddingError, OpenAIEmbedder

__all__ = ["EmbeddingError", "OpenAIEmbedder"]
