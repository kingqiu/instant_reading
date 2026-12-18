on run
	set thisApp to POSIX path of (path to me)
	set appFolder to do shell script "/usr/bin/dirname " & quoted form of thisApp
	try
		do shell script "/opt/homebrew/bin/python3 -B -E -s " & quoted form of (appFolder & "/launch.py")
	on error msg
		display alert "轻阅无法启动" message msg as warning
	end try
end run
