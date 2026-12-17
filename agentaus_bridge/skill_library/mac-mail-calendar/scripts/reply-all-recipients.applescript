-- List who a reply-all goes to, for the same message build-reply-body.applescript quotes.
--
-- osascript reply-all-recipients.applescript <account> <sender test> <subject test> [mailbox]
--
-- Prints one line per address: "TO <address>" for the original sender and its To list,
-- "CC <address>" for its Cc list, each once, leaving out every address of <account>
-- (the user's own). Prints "NO MESSAGE" when nothing matches. Reads only.
on run argv
	set acct to item 1 of argv
	set who to item 2 of argv
	set subj to item 3 of argv
	set boxName to "Inbox"
	if (count of argv) > 3 then set boxName to item 4 of argv
	set out to ""
	set seen to {}
	with timeout of 300 seconds
		tell application "Mail"
			set mine to email addresses of account acct
			set ms to (messages of mailbox boxName of account acct whose sender contains who and subject contains subj)
			if (count ms) is 0 then return "NO MESSAGE"
			set m to item 1 of ms
			repeat with x in ms
				if date received of x > date received of m then set m to contents of x
			end repeat
			set senderAddr to extract address from (sender of m)
			set toList to {senderAddr}
			repeat with r in to recipients of m
				set end of toList to (address of r)
			end repeat
			set ccList to {}
			repeat with r in cc recipients of m
				set end of ccList to (address of r)
			end repeat
		end tell
	end timeout
	repeat with a in toList
		set a to a as text
		if a is not in mine and a is not in seen then
			set end of seen to a
			set out to out & "TO " & a & linefeed
		end if
	end repeat
	repeat with a in ccList
		set a to a as text
		if a is not in mine and a is not in seen then
			set end of seen to a
			set out to out & "CC " & a & linefeed
		end if
	end repeat
	return out
end run
