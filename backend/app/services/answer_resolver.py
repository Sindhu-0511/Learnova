import re
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy.orm import Session

from app.models import PDFDocument, Question, TextbookChunk
from app.services.pdf_parser import extract_keywords
from app.services.rag_engine import call_ai_json, has_ai_credentials, retrieve_relevant_chunks


def _clean_prose_sentences(text: str, query: str) -> list[str]:
    """Split textbook text into clean prose sentences, skipping questions, footers, and timestamps."""
    normalized = re.sub(r"\s+", " ", text.replace("\n", " ")).strip()
    raw = [s.strip() for s in re.split(r"(?<=[.!?])\s+", normalized) if len(s.strip()) >= 20]
    q_low = query.strip().lower()
    out = []
    for s in raw:
        sl = s.lower()
        if s.endswith("?") or ".indd" in sl:
            continue
        if re.search(r"\d{2}-\d{2}-\d{4}\s+\d{2}:\d{2}:\d{2}", s):
            continue
        if q_low and (sl == q_low or q_low in sl):
            continue
        if re.match(r"^(?:choose the correct|fill in the blank|state whether|answer briefly|answer in detail|solve the given|hot question)", sl):
            continue
        out.append(s)
    return out


def _best_sentences(sentences: list[str], query: str, top_n: int = 3) -> list[str]:
    if not sentences:
        return []
    if len(sentences) <= top_n:
        return sentences
    try:
        vec = TfidfVectorizer(stop_words="english")
        mat = vec.fit_transform(sentences + [query])
        sims = cosine_similarity(mat[-1], mat[:-1]).flatten()
        idxs = sims.argsort()[::-1][:top_n]
        return [sentences[int(i)] for i in sorted(idxs) if sims[int(i)] > 0.05]
    except ValueError:
        return sentences[:top_n]


def _resolve_mcq_from_textbook(question: Question, prose_sentences: list[str]) -> tuple[str, str, str] | None:
    """
    Match MCQ options against textbook prose sentences containing the question's key terms.
    Returns (option_key, explanation, status) or None if ambiguous.
    """
    if not question.options or not prose_sentences:
        return None

    q_keywords = extract_keywords(question.question_text, max_keywords=6)
    # Focus on sentences that mention at least one core term from the question
    relevant = [
        s for s in prose_sentences
        if any(re.search(rf"\b{re.escape(kw)}\b", s.lower()) for kw in q_keywords)
    ]
    if not relevant:
        return None

    scores: dict[str, float] = {}
    best_sentence: dict[str, str] = {}
    for opt_key, opt_val in question.options.items():
        opt_low = str(opt_val).strip().lower()
        # Skip meta-options like "both a & b" for pure lexical matching
        if re.match(r"^(?:both|all of|none of)", opt_low):
            scores[opt_key] = 0.0
            continue
        opt_kws = extract_keywords(opt_low, max_keywords=4)
        if not opt_kws:
            scores[opt_key] = 0.0
            continue

        max_score = 0.0
        matched_sent = ""
        for s in relevant:
            sl = s.lower()
            # Boost exact phrase & keyword overlap inside sentences containing question keywords
            q_hits = sum(1 for kw in q_keywords if re.search(rf"\b{re.escape(kw)}\b", sl))
            o_hits = sum(1 for kw in opt_kws if re.search(rf"\b{re.escape(kw)}\b", sl))
            if o_hits == 0:
                continue
            phrase_bonus = 1.5 if opt_low in sl else 0.0
            # Favor sentences with stronger question-term density
            score = (o_hits / len(opt_kws)) * (1.0 + 0.5 * q_hits) + phrase_bonus
            # Also lightly check definitional co-occurrence (e.g. "depends on", "is called", "equals")
            if re.search(r"\b(?:depend|directly proportional|is called|is equal|measured by|known as|defined as)\b", sl):
                score += 0.4
            if score > max_score:
                max_score = score
                matched_sent = s
        scores[opt_key] = max_score
        best_sentence[opt_key] = matched_sent

    ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    if not ranked or ranked[0][1] <= 0:
        return None
    top_key, top_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0
    if top_score - second_score < 0.25:
        return None

    sent = best_sentence.get(top_key, "")
    explanation = f"Textbook evidence: {sent}" if sent else f"Matches option {top_key} ({question.options.get(top_key)})."
    return (top_key, explanation, "Textbook Verified Answer")


async def resolve_missing_answer(db: Session, question: Question) -> dict:
    """
    Resolve a missing answer for any question using:
    1. Already verified stored answer (if non-empty).
    2. AI + Textbook RAG (if AI_API_KEY / GEMINI_API_KEY is configured).
    3. Local Textbook-RAG prose matching (MCQ option scoring or descriptive prose extraction).
    Never invents fake official answers.
    """
    if (question.correct_answer or "").strip():
        return {
            "correct_answer": question.correct_answer,
            "explanation": question.explanation or "",
            "answer_source": question.answer_source or "pdf_answer_key",
            "answer_source_url": question.answer_source_url,
            "verification_status": question.verification_status or "Official Answer Key",
        }

    # Retrieve strictly scoped chunks ONLY from valid textbook/syllabus PDFs (never from SQP/PYQ question papers!)
    chunks = (
        db.query(TextbookChunk)
        .join(PDFDocument, TextbookChunk.pdf_id == PDFDocument.id)
        .filter(
            PDFDocument.status == "Completed",
            PDFDocument.validation_status != "rejected",
            PDFDocument.material_category.in_(("textbook", "syllabus")),
            TextbookChunk.board == question.board,
            TextbookChunk.standard == question.standard,
            TextbookChunk.medium == question.medium,
            TextbookChunk.subject == question.subject,
            TextbookChunk.chapter_id == question.chapter_id,
        )
        .limit(25)
        .all()
    )
    if not chunks:
        # Also allow verified textbook/syllabus chunks from the same board/std/medium/subject
        chunks = (
            db.query(TextbookChunk)
            .join(PDFDocument, TextbookChunk.pdf_id == PDFDocument.id)
            .filter(
                PDFDocument.status == "Completed",
                PDFDocument.validation_status != "rejected",
                PDFDocument.material_category.in_(("textbook", "syllabus")),
                TextbookChunk.board == question.board,
                TextbookChunk.standard == question.standard,
                TextbookChunk.medium == question.medium,
                TextbookChunk.subject == question.subject,
            )
            .limit(25)
            .all()
        )
    has_textbook_evidence = bool(chunks)
    if not has_textbook_evidence:
        # Fallback read-only context for AI generation only — never stamped "Textbook Verified Answer"!
        non_tb_chunks = retrieve_relevant_chunks(
            db=db,
            board=question.board,
            standard=question.standard,
            medium=question.medium,
            subject=question.subject,
            query=question.question_text,
            chapter_id=question.chapter_id,
            top_k=5,
        )
        rag_context = "\n".join(c.content for c in non_tb_chunks[:10])
    else:
        rag_context = "\n".join(c.content for c in chunks[:25])

    # 1. AI + Textbook RAG if credentials are configured
    if has_ai_credentials():
        opts_text = f"\nOptions: {question.options}" if question.options else ""
        system_prompt = (
            "You are a subject expert for 10th, 11th, and 12th standard Tamil Nadu State Board (Samacheer Kalvi) exams. "
            "Use the provided textbook context to answer the question accurately. "
            "For MCQs, set correct_answer to the exact option letter (A, B, C, or D). "
            "Return strict JSON: {\"correct_answer\": str, \"explanation\": str}"
        )
        user_prompt = (
            f"Board: {question.board} | Standard: {question.standard} | Subject: {question.subject} | "
            f"Type: {question.question_type} | Marks: {question.marks}\n"
            f"Question: {question.question_text}{opts_text}\n\n"
            f"Textbook Context:\n{rag_context[:2500]}"
        )
        try:
            res = await call_ai_json(system_prompt, user_prompt)
            if res and str(res.get("correct_answer", "")).strip():
                ans = str(res["correct_answer"]).strip()
                exp = str(res.get("explanation", "")).strip()
                if question.question_type == "MCQ":
                    m = re.match(r"^\(?([A-Da-d])\)?(?:[\).:\s]|$)", ans)
                    if m:
                        ans = m.group(1).upper()
                question.correct_answer = ans
                question.explanation = exp or f"Derived using AI with {question.subject} textbook context."
                question.answer_source = "ai_rag"
                question.verification_status = "AI-generated suggested answer"
                question.answer_classification = "AI-generated suggested answer"
                question.answer_source_type = "ai_generated"
                question.answer_source_name = "Learnova AI (Textbook Context)"
                question.keywords = extract_keywords(f"{ans} {exp}")
                db.commit()
                return {
                    "correct_answer": question.correct_answer,
                    "explanation": question.explanation,
                    "answer_source": question.answer_source,
                    "answer_source_url": question.answer_source_url,
                    "verification_status": question.verification_status,
                }
        except Exception:
            pass

    # 2. Local Textbook-RAG resolution (ONLY when evidence comes from an actual textbook/syllabus PDF!)
    if not has_textbook_evidence:
        return {
            "correct_answer": "",
            "explanation": "Answer could not be verified automatically because no matching textbook or syllabus PDF is indexed for this question. We do not fabricate verified answers from question papers alone.",
            "answer_source": "unavailable",
            "answer_source_url": None,
            "verification_status": "Unverified",
        }

    prose = _clean_prose_sentences(rag_context, question.question_text)

    if question.question_type == "MCQ" and question.options:
        matched = _resolve_mcq_from_textbook(question, prose)
        if matched:
            opt_key, exp, status = matched
            question.correct_answer = opt_key
            question.explanation = exp
            question.answer_source = "textbook_rag"
            question.verification_status = status
            question.keywords = extract_keywords(f"{question.options.get(opt_key, '')} {exp}")
            db.commit()
            return {
                "correct_answer": question.correct_answer,
                "explanation": question.explanation,
                "answer_source": question.answer_source,
                "answer_source_url": question.answer_source_url,
                "verification_status": question.verification_status,
            }

    elif question.question_type in ("1_mark", "2_mark", "3_mark", "4_mark", "5_mark", "10_mark"):
        top_n = 2 if question.marks <= 2 else (3 if question.marks <= 3 else 4)
        best = _best_sentences(prose, question.question_text, top_n=top_n)
        if best:
            ans_text = " ".join(best)
            question.correct_answer = ans_text
            question.explanation = f"Extracted from the uploaded {question.subject} chapter textbook content (Topic: {question.topic})."
            question.answer_source = "textbook_rag"
            question.verification_status = "Textbook Verified Answer"
            question.keywords = extract_keywords(ans_text)
            db.commit()
            return {
                "correct_answer": question.correct_answer,
                "explanation": question.explanation,
                "answer_source": question.answer_source,
                "answer_source_url": question.answer_source_url,
                "verification_status": question.verification_status,
            }

    return {
        "correct_answer": "",
        "explanation": "Answer could not be verified automatically from the textbook PDF. Please configure AI_API_KEY/GEMINI_API_KEY in backend/.env or review manually in Admin PDF Dataset.",
        "answer_source": "unavailable",
        "answer_source_url": None,
        "verification_status": "Unverified",
    }
