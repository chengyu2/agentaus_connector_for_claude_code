-- Build a reply body with the original message quoted below it, for the draft recipe
-- (section 4) or scripts/send-message.applescript (section 5).
--
-- osascript build-reply-body.applescript <account> <sender test> <subject test> <reply body file> [mailbox]
--
-- <sender test> and <subject test> are "contains" tests, the same ones used to find the
-- message (section 2). [mailbox] defaults to "Inbox". The reply body file holds the reply
-- text: greeting first, ending with "Thanks," and the first name, no signature block.
-- Prints the reply, a blank line, "On <date>, <sender> wrote:", and the original's own
-- text with every line prefixed "> " (older thread text quoted below it is dropped).
-- Redirect stdout to a file. Prints "NO MESSAGE" when nothing matches. Reads only.
on run argv
	set acct to item 1 of argv
	set who to item 2 of argv
	set subj to item 3 of argv
	set replyFile to item 4 of argv
	set boxName to "Inbox"
	if (count of argv) > 4 then set boxName to item 5 of argv
	set origDate to ""
	set origSender to ""
	set origText to ""
	with timeout of 300 seconds
		tell application "Mail"
			set ms to (messages of mailbox boxName of account acct whose sender contains who and subject contains subj)
			if (count ms) is 0 then return "NO MESSAGE"
			set m to item 1 of ms
			repeat with x in ms -- the newest by date: the list has no promised order
				if date received of x > date received of m then set m to contents of x
			end repeat
			set origDate to (date received of m as string)
			set origSender to (sender of m)
			set origText to (content of m)
		end tell
	end timeout
	set quoted to ""
	repeat with p in paragraphs of origText
		set p to p as text
		-- stop at the older thread: a header block or an "On ... wrote:" line
		if p starts with "From: " or p starts with "-----Original Message" then exit repeat
		if p starts with "On " and p ends with "wrote:" then exit repeat
		if p is "" then
			set quoted to quoted & ">" & linefeed
		else
			set quoted to quoted & "> " & p & linefeed
		end if
	end repeat
	set reply to read POSIX file replyFile as «class utf8»
	return reply & linefeed & linefeed & "On " & origDate & ", " & origSender & " wrote:" & linefeed & ">" & linefeed & quoted
end run
