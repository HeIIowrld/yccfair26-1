INSERT OR IGNORE INTO words (word, normalized_word)
VALUES
  ('사과', '사과'), ('바다', '바다'), ('비행기', '비행기'), ('연필', '연필'), ('학교', '학교'),
  ('컴퓨터', '컴퓨터'), ('커피', '커피'), ('고양이', '고양이'), ('강아지', '강아지'), ('도서관', '도서관'),
  ('지하철', '지하철'), ('우산', '우산'), ('모자', '모자'), ('눈사람', '눈사람'), ('태양', '태양'),
  ('달', '달'), ('별', '별'), ('자전거', '자전거'), ('축구', '축구'), ('야구', '야구');

INSERT OR IGNORE INTO game_state (id, current_word_id)
SELECT 1, id FROM words WHERE is_active = 1 ORDER BY id ASC LIMIT 1;

INSERT OR IGNORE INTO rounds (round_no, word_id)
SELECT round_no, current_word_id FROM game_state WHERE id = 1;
