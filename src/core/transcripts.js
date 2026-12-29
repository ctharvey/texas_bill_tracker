// Hearing transcripts (#30): /transcript/<vid>. scripts/atlas/sync/transcripts.py publishes one JSON page per
// recording under live/transcripts/<vid>.json and an index at live/transcripts/index.json. Pure: no DOM access.
export const TRANSCRIPT_MATCH = '^/transcript/[0-9]{1,9}$';
const VID = /^[0-9]{1,9}$/;
export const isVid = value => typeof value === 'string' && VID.test(value);
export const transcriptPath = vid => isVid(vid) ? `/transcript/${vid}` : null;
