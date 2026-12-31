import { useEffect, useState } from 'react';
import {
  BookOpen,
  ExternalLink,
  FileText,
  Maximize2,
  Minimize2,
  RefreshCw,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { api } from '../api';

const SUBJECT_GRADIENTS = [
  'linear-gradient(135deg, #2563eb 0%, #7c3aed 100%)',
  'linear-gradient(135deg, #0d9488 0%, #0284c7 100%)',
  'linear-gradient(135deg, #db2777 0%, #9333ea 100%)',
  'linear-gradient(135deg, #ea580c 0%, #f43f5e 100%)',
  'linear-gradient(135deg, #4f46e5 0%, #06b6d4 100%)',
  'linear-gradient(135deg, #059669 0%, #0d9488 100%)',
];

export default function DigitalLibrary({
  selectedBoard,
  setSelectedBoard,
  selectedStandard,
  setSelectedStandard,
  selectedMedium,
  setSelectedMedium,
}) {
  const [books, setBooks] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [activeBook, setActiveBook] = useState(null);
  const [currentPage, setCurrentPage] = useState(1);
  const [zoom, setZoom] = useState(100);
  const [fullscreen, setFullscreen] = useState(false);
  const [subjectFilter, setSubjectFilter] = useState('');

  const loadBooks = async () => {
    setLoading(true);
    setError('');
    try {
      const res = await api.getTextbooks(selectedBoard, selectedStandard, selectedMedium, subjectFilter);
      setBooks(res.textbooks || []);
    } catch (err) {
      setError(err.message);
      setBooks([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadBooks();
    setActiveBook(null);
  }, [selectedBoard, selectedStandard, selectedMedium, subjectFilter]);

  const openBook = (book, page = 1) => {
    setActiveBook(book);
    setCurrentPage(page || 1);
    setZoom(100);
  };

  const subjects = [...new Set(books.map((b) => b.subject))].sort();

  const pdfViewerSrc = activeBook?.file_url
    ? `${activeBook.file_url}#page=${currentPage}&zoom=${zoom}`
    : '';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      <div
        style={{
          background: 'linear-gradient(125deg, #451a03 0%, #92400e 52%, #b45309 100%)',
          color: '#fff',
          borderRadius: 20,
          padding: '28px 32px',
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          gap: 16,
          flexWrap: 'wrap',
          boxShadow: '0 10px 28px rgba(146,64,14,0.2)',
        }}
      >
        <div>
          <div style={{ fontSize: '0.76rem', fontWeight: 800, color: '#fde68a', letterSpacing: '0.08em', textTransform: 'uppercase' }}>
            Samacheer Kalvi Digital Bookshelf
          </div>
          <h2 style={{ fontSize: '1.55rem', fontWeight: 800, marginTop: 4 }}>
            Read Your Official TN SCERT Textbooks
          </h2>
          <p style={{ color: '#fef3c7', fontSize: '0.92rem', marginTop: 4 }}>
            {selectedBoard} • {selectedStandard} • {selectedMedium} Medium — genuine downloaded volumes with chapter jump &amp; source provenance.
          </p>
        </div>
        <button className="btn btn-sm" style={{ background: 'rgba(255,255,255,0.16)', color: '#fff', border: '1px solid rgba(255,255,255,0.34)' }} onClick={loadBooks}>
          <RefreshCw size={14} /> Refresh Shelf
        </button>
      </div>

      <div className="card" style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'flex-end', background: '#fffbeb', borderColor: '#fde68a' }}>
        <div className="form-group" style={{ minWidth: 200 }}>
          <label>Board</label>
          <select value="Tamil Nadu State Board" disabled>
            <option value="Tamil Nadu State Board">Tamil Nadu State Board</option>
          </select>
        </div>
        <div className="form-group" style={{ minWidth: 130 }}>
          <label>Standard</label>
          <select value={selectedStandard} onChange={(e) => setSelectedStandard(e.target.value)}>
            <option value="10th">10th Standard</option>
            <option value="11th">11th Standard</option>
            <option value="12th">12th Standard</option>
          </select>
        </div>
        <div className="form-group" style={{ minWidth: 130 }}>
          <label>Medium</label>
          <select value={selectedMedium} onChange={(e) => setSelectedMedium(e.target.value)}>
            <option value="English">English</option>
            <option value="Tamil">Tamil</option>
          </select>
        </div>
        <div className="form-group" style={{ minWidth: 180 }}>
          <label>Filter Subject</label>
          <select value={subjectFilter} onChange={(e) => setSubjectFilter(e.target.value)}>
            <option value="">All Available Subjects</option>
            {subjects.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}

      {activeBook && (
        <div
          className="card"
          style={
            fullscreen
              ? { position: 'fixed', inset: 16, zIndex: 100, display: 'flex', flexDirection: 'column', overflow: 'hidden', boxShadow: '0 24px 80px rgba(0,0,0,0.45)' }
              : { display: 'flex', flexDirection: 'column', gap: 14 }
          }
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
            <div>
              <div style={{ fontWeight: 800, fontSize: '1.08rem', color: '#0b1536' }}>
                {activeBook.subject} — {activeBook.volume} ({activeBook.edition})
              </div>
              <div style={{ fontSize: '0.8rem', color: '#64748b' }}>
                {activeBook.filename} • {activeBook.total_pages} pages • Source: {activeBook.source_domain || 'Admin Upload'}
              </div>
            </div>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <button className="btn btn-outline btn-sm" onClick={() => setFullscreen((f) => !f)}>
                {fullscreen ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
                {fullscreen ? 'Exit' : 'Fullscreen'}
              </button>
              {activeBook.source_url && (
                <a className="btn btn-outline btn-sm" href={activeBook.source_url} target="_blank" rel="noreferrer">
                  <ExternalLink size={14} /> Official Source
                </a>
              )}
              <button className="btn btn-outline btn-sm" onClick={() => { setFullscreen(false); setActiveBook(null); }}>
                Close Book
              </button>
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: fullscreen ? '260px 1fr' : '260px 1fr', gap: 14, flex: 1, minHeight: 540 }}>
            <div style={{ border: '1px solid #e0e7ff', borderRadius: 12, padding: 12, overflowY: 'auto', maxHeight: fullscreen ? 'calc(100vh - 140px)' : 620, background: '#f8fafc' }}>
              <div style={{ fontWeight: 700, fontSize: '0.85rem', color: '#312e81', marginBottom: 10 }}>
                Chapters ({activeBook.chapters?.length || 0})
              </div>
              {activeBook.chapters?.length ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {activeBook.chapters.map((ch) => (
                    <button
                      key={ch.id}
                      onClick={() => setCurrentPage(ch.pdf_page || 1)}
                      style={{
                        textAlign: 'left',
                        border: '1px solid #e2e8f0',
                        borderRadius: 10,
                        padding: '9px 10px',
                        background: currentPage === (ch.pdf_page || 1) ? '#ede9fe' : '#fff',
                        cursor: 'pointer',
                        fontSize: '0.82rem',
                      }}
                    >
                      <div style={{ fontWeight: 700, color: '#0b1536' }}>
                        Unit {ch.chapter_number}: {ch.chapter_name}
                      </div>
                      <div style={{ fontSize: '0.72rem', color: '#64748b', marginTop: 2 }}>
                        Page {ch.pdf_page || 1} • {ch.question_count} Qs
                      </div>
                    </button>
                  ))}
                </div>
              ) : (
                <p style={{ fontSize: '0.82rem', color: '#64748b' }}>No extracted TOC chapters yet for this volume — browse using the PDF viewer controls.</p>
              )}
            </div>

            <div style={{ border: '1px solid #cbd5e1', borderRadius: 12, overflow: 'hidden', background: '#1e293b', minHeight: 540 }}>
              {activeBook.available ? (
                <iframe
                  key={`${activeBook.id}-${currentPage}-${zoom}`}
                  title={activeBook.title}
                  src={pdfViewerSrc}
                  style={{ width: '100%', height: fullscreen ? 'calc(100vh - 140px)' : '620px', border: 'none' }}
                />
              ) : (
                <div style={{ color: '#fff', padding: 40, textAlign: 'center' }}>
                  <FileText size={36} style={{ opacity: 0.6 }} />
                  <p style={{ marginTop: 10 }}>The PDF file is not currently available on server storage.</p>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {loading ? (
        <div className="card" style={{ textAlign: 'center', padding: 40 }}>Loading real imported textbooks...</div>
      ) : books.length === 0 ? (
        <div className="card" style={{ textAlign: 'center', padding: 44 }}>
          <BookOpen size={40} color="#7c3aed" style={{ opacity: 0.65 }} />
          <h3 style={{ marginTop: 12, color: '#0b1536' }}>No textbook PDFs imported yet</h3>
          <p style={{ color: '#64748b', fontSize: '0.9rem', marginTop: 4 }}>
            No downloaded textbooks exist yet for {selectedBoard} • {selectedStandard} • {selectedMedium} Medium.
            Use the Student Dashboard or Admin Resource Management to fetch official textbooks.
          </p>
        </div>
      ) : (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))',
            gap: 20,
            padding: '22px 20px 26px',
            borderRadius: 22,
            background: 'linear-gradient(180deg, #fffbeb 0%, #fef3c7 100%)',
            border: '1.5px solid #fde68a',
            borderBottom: '12px solid #d6b88e',
            boxShadow: 'inset 0 -4px 10px rgba(146, 64, 14, 0.12)',
          }}
        >
          {books.map((book, idx) => (
            <div key={book.id} className="ln-book-card">
              <div className="ln-book-spine" style={{ background: SUBJECT_GRADIENTS[idx % SUBJECT_GRADIENTS.length] }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span style={{ fontSize: '0.72rem', fontWeight: 700, padding: '3px 9px', borderRadius: 999, background: 'rgba(255,255,255,0.22)' }}>
                    {book.volume || 'Single'}
                  </span>
                  <span style={{ fontSize: '0.72rem', opacity: 0.92 }}>{book.academic_year}</span>
                </div>
                <div>
                  <div style={{ fontSize: '1.15rem', fontWeight: 800 }}>{book.subject}</div>
                  <div style={{ fontSize: '0.78rem', opacity: 0.9 }}>{book.edition}</div>
                </div>
              </div>
              <div style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div style={{ fontSize: '0.84rem', color: '#334155', fontWeight: 600 }}>
                  {book.title}
                </div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', fontSize: '0.76rem', color: '#64748b' }}>
                  <span>{book.total_pages} pages</span>
                  <span>• {book.chapter_count} chapters</span>
                  <span>• {book.question_count} Qs</span>
                </div>
                <div style={{ fontSize: '0.74rem', color: '#0d9488', fontWeight: 600 }}>
                  Source: {book.source_domain || 'Admin Upload'}
                </div>
                <button
                  className="btn btn-primary btn-sm"
                  disabled={!book.available}
                  onClick={() => openBook(book, book.chapters?.[0]?.pdf_page || 1)}
                >
                  <BookOpen size={14} /> {book.available ? 'Open Textbook' : 'PDF Unavailable'}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
