import { useEffect, useMemo, useState } from 'react';
import {
  BookOpen,
  Clock,
  ExternalLink,
  FileText,
  Maximize2,
  Minimize2,
  RefreshCw,
  Search,
} from 'lucide-react';
import { api } from '../api';
import { getSubjectBookTheme } from './SubjectBookTheme';

const LIBRARY_CATEGORIES = [
  { id: 'all', label: 'All Volumes' },
  { id: 'languages', label: 'Languages' },
  { id: 'mathematics', label: 'Mathematics' },
  { id: 'sciences', label: 'Sciences' },
  { id: 'humanities', label: 'Humanities & Commerce' },
];

function classifyBookCategory(subject = '') {
  const s = subject.toLowerCase();
  if (s.includes('tamil') || s.includes('english')) return 'languages';
  if (s.includes('math') || s.includes('stat')) return 'mathematics';
  if (
    s.includes('physics') ||
    s.includes('chemistry') ||
    s.includes('biology') ||
    s.includes('botany') ||
    s.includes('zoology') ||
    s.includes('science') ||
    s.includes('computer')
  ) {
    return 'sciences';
  }
  return 'humanities';
}

function getBookDepthPx(pages = 0) {
  const p = Number(pages || 0);
  if (p >= 320) return 18;
  if (p >= 240) return 15;
  if (p >= 160) return 12;
  return 9;
}

function loadRecentBooks() {
  try {
    const raw = localStorage.getItem('learnova_recent_books');
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
}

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
  const [categoryTab, setCategoryTab] = useState('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [recentBooks, setRecentBooks] = useState(() => loadRecentBooks());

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
    // Track recently accessed volumes & subjects locally
    try {
      const entry = {
        id: book.id,
        subject: book.subject,
        title: book.title,
        volume: book.volume,
        page: page || 1,
        standard: selectedStandard,
        medium: selectedMedium,
      };
      const next = [entry, ...recentBooks.filter((r) => r.id !== book.id)].slice(0, 5);
      setRecentBooks(next);
      localStorage.setItem('learnova_recent_books', JSON.stringify(next));
      const prevSubj = JSON.parse(localStorage.getItem('learnova_recent_subjects') || '[]');
      const nextSubj = [book.subject, ...prevSubj.filter((s) => s !== book.subject)].slice(0, 5);
      localStorage.setItem('learnova_recent_subjects', JSON.stringify(nextSubj));
    } catch {
      /* ignore storage errors */
    }
  };

  const subjects = [...new Set(books.map((b) => b.subject))].sort();

  const filteredBooks = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return books.filter((b) => {
      if (categoryTab !== 'all' && classifyBookCategory(b.subject) !== categoryTab) return false;
      if (!q) return true;
      const inMeta = `${b.subject} ${b.title} ${b.volume || ''} ${b.edition || ''}`.toLowerCase().includes(q);
      const inCh = (b.chapters || []).some((ch) => (ch.chapter_name || '').toLowerCase().includes(q));
      return inMeta || inCh;
    });
  }, [books, categoryTab, searchQuery]);

  const pdfViewerSrc = activeBook?.available
    ? `${api.getTextbookFileUrl(activeBook.id)}#page=${currentPage}&zoom=${zoom}`
    : activeBook?.source_url
      ? `${activeBook.source_url.split('#')[0]}#page=${currentPage}&zoom=${zoom}`
      : '';

  return (
    <div className="ln-page-enter" style={{ display: 'flex', flexDirection: 'column', gap: 22 }}>
      {/* Editorial Academic Library Header */}
      <div
        style={{
          background: '#263B35',
          color: '#F7F5EF',
          borderRadius: 16,
          padding: '28px 34px',
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          gap: 20,
          flexWrap: 'wrap',
          border: '1px solid rgba(167,123,80,0.35)',
          boxShadow: '0 14px 28px -14px rgba(27,42,38,0.28)',
        }}
      >
        <div>
          <div style={{ fontSize: '0.72rem', fontWeight: 700, color: '#D4B48C', letterSpacing: '0.12em', textTransform: 'uppercase' }}>
            Samacheer Kalvi Reading Room • {selectedStandard} • {selectedMedium} Medium
          </div>
          <h2 className="ln-serif" style={{ fontSize: '1.85rem', fontWeight: 600, marginTop: 6, color: '#F7F5EF' }}>
            The Digital Textbook Collection
          </h2>
          <p style={{ color: '#E1DDD2', fontSize: '0.92rem', marginTop: 5, maxWidth: 620 }}>
            Select any cloth-bound volume to inspect its chapter catalog, jump straight to pages, and verify source provenance.
          </p>
        </div>
        <button
          className="btn btn-sm"
          style={{ background: 'rgba(247,245,239,0.1)', color: '#F7F5EF', border: '1px solid rgba(212,185,153,0.45)' }}
          onClick={loadBooks}
        >
          <RefreshCw size={14} /> Refresh Catalog
        </button>
      </div>

      {/* Recently Accessed Shelf Strip */}
      {recentBooks.length > 0 && !activeBook && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <span style={{ fontSize: '0.78rem', fontWeight: 700, color: '#68665F', display: 'inline-flex', alignItems: 'center', gap: 5 }}>
            <Clock size={14} color="#A77B50" /> Recently Opened:
          </span>
          {recentBooks.map((rb) => {
            const match = books.find((b) => b.id === rb.id);
            const th = getSubjectBookTheme(rb.subject);
            return (
              <button
                key={rb.id}
                type="button"
                className="ln-recent-chip"
                onClick={() => match && openBook(match, rb.page || 1)}
                disabled={!match}
                title={rb.title}
              >
                <span className="ln-recent-dot" style={{ background: th.spine }} />
                {rb.subject} ({rb.volume || 'Vol'})
              </button>
            );
          })}
        </div>
      )}

      {/* Clean Search & Filter Bar */}
      <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 14, padding: '18px 20px' }}>
        <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <div className="form-group" style={{ flex: '1 1 240px' }}>
            <label className="form-label">Search Catalog</label>
            <div style={{ position: 'relative' }}>
              <Search size={15} color="#68665F" style={{ position: 'absolute', left: 11, top: '50%', transform: 'translateY(-50%)' }} />
              <input
                className="input"
                style={{ paddingLeft: 34, background: '#FFFFFF' }}
                placeholder="Search subject, book title, or chapter name..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
            </div>
          </div>
          <div className="form-group" style={{ minWidth: 130 }}>
            <label className="form-label">Standard</label>
            <select className="select" value={selectedStandard} onChange={(e) => setSelectedStandard(e.target.value)}>
              <option value="10th">10th Standard</option>
              <option value="11th">11th Standard</option>
              <option value="12th">12th Standard</option>
            </select>
          </div>
          <div className="form-group" style={{ minWidth: 130 }}>
            <label className="form-label">Medium</label>
            <select className="select" value={selectedMedium} onChange={(e) => setSelectedMedium(e.target.value)}>
              <option value="English">English</option>
              <option value="Tamil">Tamil</option>
            </select>
          </div>
          <div className="form-group" style={{ minWidth: 170 }}>
            <label className="form-label">Subject</label>
            <select className="select" value={subjectFilter} onChange={(e) => setSubjectFilter(e.target.value)}>
              <option value="">All Subjects</option>
              {subjects.map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </select>
          </div>
        </div>

        <div className="ln-lib-tabs" role="tablist" aria-label="Subject categories">
          {LIBRARY_CATEGORIES.map((cat) => (
            <button
              key={cat.id}
              type="button"
              role="tab"
              aria-selected={categoryTab === cat.id}
              className={`ln-lib-tab ${categoryTab === cat.id ? 'active' : ''}`}
              onClick={() => setCategoryTab(cat.id)}
            >
              {cat.label}
            </button>
          ))}
          <span style={{ marginLeft: 'auto', alignSelf: 'center', fontSize: '0.78rem', color: '#68665F' }}>
            Showing <strong>{filteredBooks.length}</strong> of {books.length} volume{books.length === 1 ? '' : 's'}
          </span>
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}

      {/* Organized Library Chapter Index & Embedded Volume Reader */}
      {activeBook && (
        <div
          className="card"
          style={
            fullscreen
              ? { position: 'fixed', inset: 16, zIndex: 100, display: 'flex', flexDirection: 'column', overflow: 'hidden', boxShadow: '0 24px 70px rgba(41,43,41,0.42)' }
              : { display: 'flex', flexDirection: 'column', gap: 14 }
          }
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10, paddingBottom: 10, borderBottom: '1px solid #E1DDD2' }}>
            <div>
              <div className="ln-serif" style={{ fontWeight: 700, fontSize: '1.22rem', color: '#263B35' }}>
                {activeBook.subject} — {activeBook.volume} ({activeBook.edition})
              </div>
              <div style={{ fontSize: '0.8rem', color: '#68665F', marginTop: 2 }}>
                {activeBook.filename} • {activeBook.total_pages} pages • Page <strong>{currentPage}</strong> • Source: {activeBook.source_domain || 'Admin Upload'}
              </div>
            </div>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <button className="btn btn-outline btn-sm" onClick={() => setFullscreen((f) => !f)}>
                {fullscreen ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
                {fullscreen ? 'Exit' : 'Fullscreen'}
              </button>
              {activeBook.source_url && (
                <a className="btn btn-outline btn-sm" href={`${activeBook.source_url.split('#')[0]}#page=${currentPage}`} target="_blank" rel="noreferrer">
                  <ExternalLink size={14} /> Open at Page {currentPage}
                </a>
              )}
              <button className="btn btn-primary btn-sm" onClick={() => { setFullscreen(false); setActiveBook(null); }}>
                Close Volume
              </button>
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'minmax(230px, 280px) 1fr', gap: 16, flex: 1, minHeight: 540 }}>
            <div style={{ border: '1px solid #E1DDD2', borderRadius: 10, padding: 12, overflowY: 'auto', maxHeight: fullscreen ? 'calc(100vh - 150px)' : 620, background: '#F7F5EF' }}>
              <div style={{ fontWeight: 700, fontSize: '0.82rem', color: '#263B35', letterSpacing: '0.04em', textTransform: 'uppercase', marginBottom: 10 }}>
                Contents ({activeBook.chapters?.length || 0} Chapters)
              </div>
              {activeBook.chapters?.length ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {activeBook.chapters.map((ch) => {
                    const isCur = currentPage === (ch.pdf_page || 1);
                    return (
                      <button
                        key={ch.id}
                        type="button"
                        onClick={() => setCurrentPage(ch.pdf_page || 1)}
                        className={`ln-chapter-catalog-item ${isCur ? 'active' : ''}`}
                      >
                        <div style={{ fontWeight: 600, color: '#292B29', fontSize: '0.83rem' }}>
                          <span style={{ color: '#A77B50', fontWeight: 700 }}>Ch {ch.chapter_number}.</span> {ch.chapter_name}
                        </div>
                        <div style={{ fontSize: '0.72rem', color: '#68665F', marginTop: 3 }}>
                          p. {ch.pdf_page || 1} • {ch.question_count} question{ch.question_count === 1 ? '' : 's'}
                        </div>
                      </button>
                    );
                  })}
                </div>
              ) : (
                <p style={{ fontSize: '0.82rem', color: '#68665F' }}>No extracted table of contents yet — browse directly using the reader controls.</p>
              )}
            </div>

            <div style={{ border: '1px solid #CFC7B4', borderRadius: 10, overflow: 'hidden', background: '#292B29', minHeight: 540, display: 'flex', flexDirection: 'column' }}>
              {pdfViewerSrc ? (
                <>
                  {!activeBook.available && activeBook.source_url && (
                    <div style={{ background: '#EEEAE0', color: '#292B29', padding: '7px 12px', fontSize: '0.78rem', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, borderBottom: '1px solid #E1DDD2' }}>
                      <span>Streaming from official source ({activeBook.source_domain || 'SCERT'}). If the preview stays blank, use <strong>Open at Page {currentPage}</strong> above.</span>
                    </div>
                  )}
                  <iframe
                    key={`${activeBook.id}-${currentPage}-${zoom}`}
                    title={activeBook.title}
                    src={pdfViewerSrc}
                    style={{ width: '100%', flex: 1, height: fullscreen ? 'calc(100vh - 150px)' : '620px', border: 'none' }}
                  />
                </>
              ) : (
                <div style={{ color: '#F7F5EF', padding: 40, textAlign: 'center' }}>
                  <FileText size={36} style={{ opacity: 0.65 }} />
                  <p style={{ marginTop: 10 }}>This PDF file is not currently available on local storage.</p>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Signature Standing 3D Bookshelf */}
      {loading ? (
        <div className="card" style={{ textAlign: 'center', padding: 40, color: '#68665F' }}>Retrieving catalog volumes...</div>
      ) : filteredBooks.length === 0 ? (
        <div className="card" style={{ textAlign: 'center', padding: 46 }}>
          <BookOpen size={38} color="#A77B50" />
          <h3 className="ln-serif" style={{ marginTop: 12, color: '#263B35', fontSize: '1.28rem' }}>No matching textbooks on this shelf</h3>
          <p style={{ color: '#68665F', fontSize: '0.9rem', marginTop: 6 }}>
            Try another category tab or search term, or import official {selectedStandard} {selectedMedium} textbooks from the Dashboard.
          </p>
        </div>
      ) : (
        <div className="ln-bookshelf-wood">
          {filteredBooks.map((book, idx) => {
            const theme = getSubjectBookTheme(book.subject, idx);
            const depthPx = getBookDepthPx(book.total_pages);
            return (
              <div
                key={book.id}
                className="ln-3d-book"
                style={{ '--book-depth': `${depthPx}px` }}
              >
                <div className="ln-3d-book-cover" style={{ background: theme.cover, minHeight: 168 }}>
                  <div className="ln-book-foil-frame" aria-hidden="true" />
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, position: 'relative', zIndex: 1 }}>
                    <span style={{ fontSize: '0.67rem', fontWeight: 700, padding: '2px 8px', borderRadius: 3, border: '1px solid rgba(212,185,153,0.45)', color: '#F2EBE0', letterSpacing: '0.05em', textTransform: 'uppercase' }}>
                      {book.volume || 'Single'}
                    </span>
                    <span style={{ fontSize: '0.7rem', color: '#E1DDD2', fontWeight: 600 }}>{book.academic_year}</span>
                  </div>
                  <div style={{ position: 'relative', zIndex: 1 }}>
                    <div className="ln-book-title-serif" style={{ fontSize: '1.34rem', lineHeight: 1.18, color: '#F7F5EF' }}>
                      {book.subject}
                    </div>
                    <div style={{ fontSize: '0.74rem', color: '#E8E3D8', marginTop: 4 }}>{theme.tagline}</div>
                    <div style={{ fontSize: '0.68rem', color: '#D4B48C', marginTop: 2 }}>{book.edition}</div>
                  </div>
                  <span className="ln-book-emblem" aria-hidden="true">{theme.emblem}</span>
                  <span className="ln-book-ribbon" aria-hidden="true" style={{ background: theme.spine === '#3F151F' ? '#A77B50' : '#A65D45' }} />
                </div>
                <div style={{ padding: '14px 16px 16px', display: 'flex', flexDirection: 'column', gap: 10, flex: 1, justifyContent: 'space-between', background: '#FFFFFF' }}>
                  <div>
                    <div style={{ fontSize: '0.84rem', color: '#292B29', fontWeight: 600, lineHeight: 1.38 }}>
                      {book.title}
                    </div>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 8 }}>
                      <span style={{ fontSize: '0.7rem', fontWeight: 600, padding: '2px 8px', borderRadius: 4, background: '#EEEAE0', color: '#292B29' }}>
                        {book.total_pages} pp.
                      </span>
                      <span style={{ fontSize: '0.7rem', fontWeight: 600, padding: '2px 8px', borderRadius: 4, background: '#EEEAE0', color: '#263B35' }}>
                        {book.chapter_count} ch.
                      </span>
                      <span style={{ fontSize: '0.7rem', fontWeight: 600, padding: '2px 8px', borderRadius: 4, background: '#E7EFEA', color: '#263B35' }}>
                        {book.question_count} Qs
                      </span>
                    </div>
                    <div style={{ fontSize: '0.71rem', color: '#68665F', marginTop: 8 }}>
                      {book.source_domain || 'Admin Upload'}
                    </div>
                  </div>
                  <button
                    className="btn btn-primary btn-sm"
                    style={{ width: '100%', justifyContent: 'center', borderRadius: 8 }}
                    disabled={!book.available && !book.source_url}
                    onClick={() => openBook(book, book.chapters?.[0]?.pdf_page || 1)}
                  >
                    <BookOpen size={14} /> {book.available || book.source_url ? 'Open Volume' : 'PDF Unavailable'}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
