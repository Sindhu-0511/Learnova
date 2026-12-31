# SmartLearn AI — 10th, 11th & 12th Standard Smart Learning & Mock Test Platform

An AI-powered educational platform built with **React + Vite + CSS** and **Python + FastAPI + SQLite/PostgreSQL**, exclusively for **10th, 11th, and 12th standard** students.

## Features
- **Strict Standard Access**: Enforces 10th, 11th, and 12th standards only across both UI and API validation.
- **Admin PDF Dataset Dashboard**: Upload textbook PDFs organized by Standard, Subject, Chapter Number, and Chapter Name; extracts text via PyMuPDF/pdfplumber, detects topics, questions, answers, and marking schemes, and indexes RAG chunks.
- **Student Dashboard**: Select 10th, 11th, or 12th standard, browse subjects, and save student profile.
- **Chapter-Wise Question Generator**: Practice MCQs, 1-mark, 2-mark, 3-mark, and 5-mark questions strictly scoped to the selected standard, subject, and chapter PDF.
- **Online Mock Test**: Chapter-wise or full-syllabus timed exams with countdown timer, question navigation palette, Next/Previous controls, and submission confirmation modal.
- **Automatic Answer Evaluation**: Exact MCQ grading + AI/RAG descriptive answer evaluation with partial marking, explanations, and missed-point feedback.
- **Result Dashboard**: Score donut chart, topic-wise bar chart, AI performance feedback, and question-wise corrections.

## Running the Backend (Python + FastAPI)

Requires **Python 3.10+**.

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload --port 8000
```

To migrate from SQLite to PostgreSQL, update `DATABASE_URL` in `backend/.env`:
```env
DATABASE_URL=postgresql+psycopg2://postgres:password@localhost:5432/smart_learning
```

## Running the Frontend (React + Vite)

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173` in your browser.
