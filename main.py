

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import os
from dotenv import load_dotenv
from typing import List, Any
import json
from summary_full_doc import summary_tool
from check_index import check_index_tool
from search_doc import search_doc_tool
from ask_result_format import ask_result_tool
from text_embedding import create_embedding
from search_policy import policy_tool
from summary_policy import policy_summary_tool
from all_policies import all_policies_tool
from iteration import iterative_tool
from document_summary import document_summary_tool

load_dotenv(".env")

app = FastAPI()

# Disable (liberalize) CORS: allow all origins/headers/methods
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)



class ScoreRequest(BaseModel):
    chat_history: List[Any] = Field(default_factory=list, description="Prior turns of the chat (optional)")
    question: str = Field(..., description="User question / document text")
    query_type: int = Field(..., description="Query type selector")
    group: List[str] = Field(..., description="Group identifiers")
    language: str = Field(..., description="Language code / name")
    filename: str = Field(..., description="Source filename")

class ScoreResponse(BaseModel):
    answer: str

@app.get("/")
def read_root():
    return {"message": "Hello, FastAPI!"}


@app.post("/score", response_model=ScoreResponse)
def score_endpoint(req: ScoreRequest):
    # Branch: if query_type == 1 and filename provided, run summary_tool
    if req.query_type == 1 and req.filename:
        try:
            summary_data = summary_tool(req.filename)
            # Compact JSON serialization for response
            return ScoreResponse(answer=json.dumps(summary_data, ensure_ascii=False))
        except Exception as e:
            return ScoreResponse(answer=f"Error generating summary for '{req.filename}': {e}")

    # Branch: if query_type == 99 and filename provided, run check_index_tool
    if req.query_type == 99 and req.filename:
        try:
            exists = check_index_tool(req.filename)
            return ScoreResponse(answer="true" if exists else "false")
        except Exception as e:
            return ScoreResponse(answer=f"Error checking index for '{req.filename}': {e}")

    # Branch: if query_type == 10, run iterative_tool to get unused policies for the document
    if req.query_type == 10 and req.filename and req.language:
        try:
            result = iterative_tool(req.filename, req.language)
            return ScoreResponse(answer=json.dumps(result, ensure_ascii=False))
        except Exception as e:
            return ScoreResponse(answer=f"Error processing query_type 10 for '{req.filename}': {e}")

    # Branch: if query_type == 0, fetch all policies and summarize against the input text
    if req.query_type == 0 and req.question:
        try:
            policies = all_policies_tool()
            summary_obj = policy_summary_tool(req.question, policies)
    
            return ScoreResponse(answer=json.dumps(summary_obj, ensure_ascii=False))
        except Exception as e:
            return ScoreResponse(answer=f"Error processing query_type 0: {e}")

    # Branch: if query_type == 2, embed the question, list relevant policies, then summarize
    if req.query_type == 2 and req.question:
        try:
            # 1) Create embedding for the query text
            emb = create_embedding(req.question)
            # 2) Retrieve matching policies (language-aware; use provided language if any)
            policies = policy_tool(req.question, emb, req.group, req.language)
            # 3) Summarize/compare input text against the policy list
            summary_obj = document_summary_tool(req.language, req.question, policies)
            return ScoreResponse(answer=json.dumps(summary_obj, ensure_ascii=False))
        except Exception as e:
            return ScoreResponse(answer=f"Error processing query_type 2: {e}")

    # Branch: if query_type == 3, create embedding for the query, run search, then format answer
    if req.query_type == 3 and req.question and req.filename:
        try:
            # 1) Create embedding for the query text
            emb = create_embedding(req.question)
            # 2) Run search with vector + filter by filename
            search_results = search_doc_tool(req.question, emb, req.filename)
            # 3) Use LLM to format/answer based on search results and language
            answer_obj = ask_result_tool(req.question, search_results, req.language)
            return ScoreResponse(answer=json.dumps(answer_obj, ensure_ascii=False))
        except Exception as e:
            return ScoreResponse(answer=f"Error processing query_type 3 for '{req.filename}': {e}")

    # Default placeholder path
    synthesized_answer = (
        f"Processed query_type={req.query_type} for file '{req.filename}' in language '{req.language}'. "
        f"Groups={len(req.group)}. Question (truncated): {req.question[:120]}..."
    )
    return ScoreResponse(answer=synthesized_answer)


