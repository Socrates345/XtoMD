// The feeds you follow: Substack, blogs, any RSS or Atom feed, YouTube channels. One per line, as in x.md.
// Their new posts go to the daily RSS brief ("New to read") (docs/usage.md#feeds).
// Every line here is a comment: take the "//" off a line to follow that feed, or add your own.
//
// A feed is:
//   substack:NAME           https://NAME.substack.com/feed
//   youtube:UC...           a channel, by the 24-character id on its page
//   https://...             a feed's address, or a site's: its feed is found at the first fetch
//   https://... | page:/Post/   a site with no feed: its page's links under /Post/ are its posts
// As an address holds "//", a comment starts only at the beginning of a line or after a space.
//
// After a feed:
//   name:Example Econ       credited instead of the feed's own title
//   priority:high           its new posts come first in their group
//   readlater:off           listed in the brief without a box to tick
//   recap:on                a busy news feed: its new posts summed up by the model in a few items, no box
//   only:a, b               keeps only the posts whose title or subtitle has one of these keywords
//   hide:a, b               drops the posts whose title or subtitle has one of these keywords
// After a "## group" header: readlater, only and hide, for every feed of the group.

// substack:example | name:Example Econ
// https://blog.example.org/feed.xml
// https://news.example.org/rss | name:Example News | recap:on

// ## videos | readlater:off
// youtube:UCxxxxxxxxxxxxxxxxxxxxxx
