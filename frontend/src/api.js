const API_BASE = import.meta.env.VITE_API_BASE || '/api';

export function getAuthToken() {
  return localStorage.getItem('smartlearn_token') || '';
}

export function setAuthSession(token, role) {
  if (token) {
    localStorage.setItem('smartlearn_token', token);
    localStorage.setItem('smartlearn_role', role || '');
  } else {
    localStorage.removeItem('smartlearn_token');
    localStorage.removeItem('smartlearn_role');
  }
}

async function rawRequest(path, options = {}) {
  const method = (options.method || 'GET').toUpperCase();
  const token = getAuthToken();
  const headers = { ...(options.headers || {}) };
  if (token && !headers.Authorization) {
    headers.Authorization = `Bearer ${token}`;
  }

  let res;
  try {
    res = await fetch(`${API_BASE}${path}`, { ...options, headers });
  } catch (networkErr) {
    throw new Error(
      `Cannot connect to Learnova AI backend (${method} ${API_BASE}${path}). Please ensure FastAPI is running on port 8001.`
    );
  }

  const contentType = res.headers.get('content-type') || '';
  const data = contentType.includes('application/json') ? await res.json() : await res.text();
  if (!res.ok) {
    const rawDetail =
      typeof data === 'object' && data?.detail ? data.detail : `Request failed (${res.status})`;
    const detailStr =
      typeof rawDetail === 'string'
        ? rawDetail
        : rawDetail?.message || JSON.stringify(rawDetail);
    if (res.status === 404 && detailStr === 'Not Found') {
      throw new Error(
        `HTTP 404 on ${method} ${API_BASE}${path}: Endpoint not found. Verify Learnova AI FastAPI is running on port 8001.`
      );
    }
    const err = new Error(`HTTP ${res.status} (${method} ${path}): ${detailStr}`);
    err.status = res.status;
    err.detail = rawDetail;
    throw err;
  }
  return { status: res.status, data };
}

async function request(path, options = {}) {
  const { data } = await rawRequest(path, options);
  return data;
}

export const api = {
  health: () => request('/health'),

  // Authentication
  registerStudent: (payload) =>
    request('/auth/student/register', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  loginStudent: (payload) =>
    request('/auth/student/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  loginAdmin: (payload) =>
    request('/auth/admin/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  getMe: () => request('/auth/me'),
  updateMyProfile: (payload) =>
    request('/auth/me', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  getAcademicGroups: (board, standard) =>
    request(`/auth/groups?board=${encodeURIComponent(board)}&standard=${encodeURIComponent(standard)}`),

  // Digital Textbook Library
  getTextbooks: (board, standard, medium = 'English', subject = '') => {
    const params = new URLSearchParams({ board, standard, medium });
    if (subject) params.set('subject', subject);
    return request(`/textbooks?${params.toString()}`);
  },
  getTextbookFileUrl: (pdfId) => `${API_BASE}/textbooks/${pdfId}/file`,

  // Progress & Achievements
  getMyProgress: () => request('/students/progress'),
  getMyAchievements: () => request('/students/achievements'),

  // Mock test auto-save
  autosaveMockTest: (mockTestId, answers) =>
    request(`/mock-tests/${mockTestId}/autosave`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ answers }),
    }),

  // Admin extended management
  getAdminStudents: () => request('/admin/students'),
  archivePdf: (pdfId, archived = true) =>
    request(`/admin/pdfs/${pdfId}/archive?archived=${archived ? 'true' : 'false'}`, {
      method: 'POST',
    }),
  getAdminReviews: (status = 'pending') =>
    request(`/admin/reviews?status=${encodeURIComponent(status)}`),
  resolveAdminReview: (reviewId, finalMarks, notes = '') =>
    request(
      `/admin/reviews/${reviewId}/resolve?final_marks=${encodeURIComponent(finalMarks)}&notes=${encodeURIComponent(notes)}`,
      { method: 'POST' }
    ),
  getAdminSystemHealth: () => request('/admin/system-health'),

  // Dynamic External Resource Discovery & Async Job Polling
  discoverOfficialResources: (payload) =>
    request('/resources/discover', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  fetchOfficialResources: (payload) =>
    rawRequest('/resources/fetch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  getResourceJob: (jobId) => request(`/resources/jobs/${jobId}`),
  getResourceJobTrace: (jobId) => request(`/resources/jobs/${jobId}/trace`),
  getAiStatus: () => request('/ai/status'),
  searchOfficialResources: (paramsObj = {}) => {
    const params = new URLSearchParams();
    Object.entries(paramsObj).forEach(([k, v]) => {
      if (v) params.set(k, String(v));
    });
    const qs = params.toString();
    return request(`/resources/search${qs ? `?${qs}` : ''}`);
  },
  getResourceStatus: (board, standard, medium = 'English', subject = '') => {
    const params = new URLSearchParams({ board, standard, medium });
    if (subject) params.set('subject', subject);
    return request(`/resources/status?${params.toString()}`);
  },

  // Students & Catalog
  getSyllabus: (board = 'Tamil Nadu State Board', standard = '10th', medium = 'English') =>
    request(
      `/students/syllabus?board=${encodeURIComponent(board)}&standard=${encodeURIComponent(
        standard
      )}&medium=${encodeURIComponent(medium)}`
    ),
  createStudent: (payload) =>
    request('/students', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  getCatalog: (board = 'Tamil Nadu State Board', standard = '10th', medium = 'English') =>
    request(
      `/students/catalog?board=${encodeURIComponent(board)}&standard=${encodeURIComponent(
        standard
      )}&medium=${encodeURIComponent(medium)}`
    ),
  getStudentResults: (studentId) => request(`/students/${studentId}/results`),
  searchLibrary: (board, standard, medium, q, category = '', examYear = '') => {
    const params = new URLSearchParams({ board, standard, medium, q });
    if (category) params.set('category', category);
    if (examYear) params.set('exam_year', examYear);
    return request(`/students/search?${params.toString()}`);
  },

  // Admin PDF Dataset Management
  getAdminStats: () => request('/admin/stats'),
  listPdfs: (board = '', standard = '', subject = '', status = '', materialCategory = '') => {
    const params = new URLSearchParams();
    if (board) params.set('board', board);
    if (standard) params.set('standard', standard);
    if (subject) params.set('subject', subject);
    if (status) params.set('status', status);
    if (materialCategory) params.set('material_category', materialCategory);
    const qs = params.toString();
    return request(`/admin/pdfs${qs ? `?${qs}` : ''}`);
  },
  uploadPdf: (formData) =>
    request('/admin/upload-pdf', {
      method: 'POST',
      body: formData,
    }),
  reprocessPdf: (pdfId) => request(`/admin/pdfs/${pdfId}/reprocess`, { method: 'POST' }),
  deletePdf: (pdfId) => request(`/admin/pdfs/${pdfId}`, { method: 'DELETE' }),
  getPdfQuestions: (pdfId) => request(`/admin/pdfs/${pdfId}/questions`),
  addQuestion: (payload) =>
    request('/admin/questions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  updateQuestion: (questionId, payload) =>
    request(`/admin/questions/${questionId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  deleteQuestion: (questionId) => request(`/admin/questions/${questionId}`, { method: 'DELETE' }),

  // External Syllabus & Textbook Research (Admin)
  discoverResources: (payload) =>
    request('/admin/external-resources/discover', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  listExternalResources: (board = '', standard = '', medium = '', subject = '', category = '', validationStatus = '') => {
    const params = new URLSearchParams();
    if (board) params.set('board', board);
    if (standard) params.set('standard', standard);
    if (medium) params.set('medium', medium);
    if (subject) params.set('subject', subject);
    if (category) params.set('category', category);
    if (validationStatus) params.set('validation_status', validationStatus);
    const qs = params.toString();
    return request(`/admin/external-resources${qs ? `?${qs}` : ''}`);
  },
  approveResource: (resourceId) =>
    request(`/admin/external-resources/${resourceId}/approve`, { method: 'POST' }),
  importOfficialResources: (payload) =>
    request('/admin/import-official', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  listImportJobs: () => request('/admin/import-jobs'),
  retryImportJob: (jobId) => request(`/admin/import-jobs/${jobId}/retry`, { method: 'POST' }),
  getAdminSourceHealth: () => request('/admin/sources/health'),
  getFetchLogs: () => request('/admin/fetch-logs'),
  refreshResources: () => request('/admin/refresh-resources', { method: 'POST' }),

  // Handwritten Answer Image Upload
  uploadHandwrittenImages: (files) => {
    const formData = new FormData();
    files.forEach((f) => formData.append('files', f));
    return request('/uploads/handwritten-answer', {
      method: 'POST',
      body: formData,
    });
  },

  // Chapter-wise Question Generator & Practice
  generateQuestions: (payload) =>
    request('/practice/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  evaluatePractice: (payload) =>
    request('/practice/evaluate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  getQuestionSolution: (questionId) => request(`/practice/question/${questionId}/solution`),
  getPreviousYearQuestions: (
    board,
    standard,
    medium,
    subject = '',
    chapterId = '',
    examYear = '',
    questionType = '',
    marks = '',
    questionCategory = 'previous_year'
  ) => {
    const params = new URLSearchParams({ board, standard, medium, question_category: questionCategory });
    if (subject) params.set('subject', subject);
    if (chapterId) params.set('chapter_id', String(chapterId));
    if (examYear) params.set('exam_year', examYear);
    if (questionType) params.set('question_type', questionType);
    if (marks) params.set('marks', String(marks));
    return request(`/practice/previous-year?${params.toString()}`);
  },

  // Online Mock Tests (returns { status, data } so HTTP 202 async job polling works!)
  startMockTest: (payload) =>
    rawRequest('/mock-tests/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  submitMockTest: (mockTestId, answers) =>
    request(`/mock-tests/${mockTestId}/submit`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ answers }),
    }),
  getMockTestResult: (mockTestId) => request(`/mock-tests/${mockTestId}/result`),
  getMockTestHistory: (studentId = null) =>
    request(`/mock-tests/history${studentId ? `?student_id=${studentId}` : ''}`),

  // Admin Answer Management
  getAdminAnswers: (params = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && String(v).trim() !== '') qs.set(k, String(v));
    });
    return request(`/admin/answers?${qs.toString()}`);
  },
  updateAdminAnswer: (questionId, payload) =>
    request(`/admin/answers/${questionId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  approveAdminAnswer: (questionId, approve, notes = '') =>
    request(`/admin/answers/${questionId}/approve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approve, notes }),
    }),
  reprocessAdminAnswers: () =>
    request('/admin/answers/reprocess', { method: 'POST' }),
  getAdminAnswerLogs: (limit = 40) =>
    request(`/admin/answers/logs?limit=${limit}`),
  discoverGuideAnswers: (standards = ['10th', '11th', '12th']) =>
    request(`/admin/answers/discover-guides?standards=${encodeURIComponent(standards.join(','))}`, {
      method: 'POST',
    }),
  fetchSeparateAnswerKeys: ({ standard = '10th', subject = 'Tamil', medium = 'Tamil', exam_year = '2025' } = {}) =>
    request(
      `/admin/answers/fetch-keys?standard=${encodeURIComponent(standard)}&subject=${encodeURIComponent(subject)}&medium=${encodeURIComponent(medium)}&exam_year=${encodeURIComponent(exam_year)}`,
      { method: 'POST' }
    ),
  reprocessUnavailableAnswers: () =>
    request('/admin/answers/reprocess-unavailable', { method: 'POST' }),
  getExtractionValidation: () => request('/admin/extraction-validation'),
  getQualityReport: () => request('/admin/quality-report'),

  // AI Batch Answer Generation (Gemini)
  getAIGenerationStatus: () => request('/admin/ai-generation/status'),
  testAIGenerationConnection: () =>
    request('/admin/ai-generation/test-connection', { method: 'POST' }),
  startAIGeneration: (payload) =>
    request('/admin/ai-generation/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  pauseAIGeneration: () =>
    request('/admin/ai-generation/pause', { method: 'POST' }),
  resumeAIGeneration: () =>
    request('/admin/ai-generation/resume', { method: 'POST' }),
};
