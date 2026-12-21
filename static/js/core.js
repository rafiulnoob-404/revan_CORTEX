// core: DOM refs, shared state, tiny helpers
const chatContainer = document.getElementById('chat-container');
const chatInput = document.getElementById('chat-input');
const sendBtn = document.getElementById('send-btn');
const fileTree = document.getElementById('file-tree');
const uploadBtn = document.getElementById('upload-btn');
const fileInput = document.getElementById('file-input');
const stopBtn = document.getElementById('stop-btn');
let userStopped = false;

let sessionId = null;      // current chat session (workspace/chat/<id>); created on the first message
let AGENTS = {};           // key -> {key, name, role, color, default}; loaded from /api/agents
let currentAgent = null;   // key of the agent that receives the next message
let isGenerating = false;

const escHtml = t => String(t == null ? '' : t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

// Auto-scroll only while the reader is at the bottom. Scrolling up pauses it; "Latest" (or sending) resumes it.
const jumpBtn = document.getElementById('jump-bottom');
let stickBottom = true;
const nearBottom = () => chatContainer.scrollHeight - chatContainer.scrollTop - chatContainer.clientHeight < 80;
function updateJump() { jumpBtn.hidden = stickBottom || !isGenerating; }
chatContainer.addEventListener('scroll', () => { stickBottom = nearBottom(); updateJump(); }, { passive: true });
function scrollToBottom(force) {
  if (force) stickBottom = true;
  if (stickBottom) chatContainer.scrollTop = chatContainer.scrollHeight;
  updateJump();
}
jumpBtn.addEventListener('click', () => scrollToBottom(true));
