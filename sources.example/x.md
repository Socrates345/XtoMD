// One X handle per line. "//" starts a comment ("#" still does too, but a line
// that opens with it shows as a big heading in Obsidian or on GitHub).
// Everything else is written variable:value, in "|" fields, in any order.
//
// After a handle:
//   name:Frank Wire   shown instead of @handle
//   priority:high     its tweets sort first and are shown in full (default: normal)
//   reposts:off       drops its plain reposts, one with its own comment is kept (default: on)
//   images:off        keeps its tweets as text, without their pictures; one of pictures alone
//                     is dropped (default: on)
//   only:a, b         keeps only its tweets with one of these keywords
//   hide:a, b         drops its tweets with one of these keywords
//   ads:off           the brief hides its ads, found by the model (default: on)
//   level:low         how much of its tweets the brief keeps, instead of its group's level
// After a "## group" header, which splits the handles into sections:
//   level:high        how much of the group the brief keeps: high, normal or low (default: normal)
//   recap:on          a group only worth its overall picture, its image tweets still shown whole;
//                     it ignores level (default: off)
//   reposts:off       for every handle of the group that does not say reposts:on
//   images:off        for every handle of the group that does not say images:on
//   only:a, b         for every handle of the group, added to each handle's own
//   hide:a, b         the same
//   ads:off           for every handle of the group that does not say ads:on
//
// A keyword counts from the start of a word, in any case: ad finds "ads" and
// "#ad", not "made". One that holds a #, a // or a comma goes in double quotes.
// Lines written the old way still load (handle | Display Name | priority, and
// "## group | recap" or "| high").

alice

## finance | level:high | hide:presale
NewsFrank | name:Frank Wire | priority:high
gina_alerts | reposts:off   // a comment can end a line too
jumper | only:airdrop, "#alpha"

## chatter | recap:on
dave
