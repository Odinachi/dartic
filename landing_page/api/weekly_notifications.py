"""Weekly push notification, sent every Friday by a Vercel Cron Job.

The cron calls GET /api/cron/weekly-notification (see vercel.json). Each run
picks a random message from MESSAGES, skipping the ones sent in the last
RECENT_WINDOW weeks so nobody sees a repeat for most of a year, and sends it
to the FCM topic every app install subscribes to (TOPIC).

State lives in Firestore at Meta/weeklyNotification:
  recent    indexes of the last RECENT_WINDOW messages sent (newest last)
  lastSent  date (YYYY-MM-DD, UTC) of the last send; a second run on the
            same day does nothing, so a retried cron can't double-send
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date
from typing import Callable

TOPIC = "all"
STATE_DOC = "Meta/weeklyNotification"
RECENT_WINDOW = 40
# The campaign runs for a year from launch. Later runs do nothing.
DEFAULT_END_DATE = date(2027, 11, 26)

# (title, body). Keep titles under ~40 characters and bodies under ~110 so
# they aren't cut off on lock screens.
MESSAGES: list[tuple[str, str]] = [
    # ── Come back ──
    ("Your Dart is waiting", "One short lesson today keeps it fresh. Pick up where you left off."),
    ("Got 15 minutes?", "That's one Dartic lesson and its quiz. Small steps add up fast."),
    ("Friday code break", "Swap one scroll session for one lesson. Future you will thank you."),
    ("Miss us?", "Your next lesson is one tap away, right where you left it."),
    ("Small win, big week", "End the week by finishing one lesson. It takes less time than you think."),
    ("Keep the habit alive", "Consistency beats cramming. Open Dartic and do one thing today."),
    ("Where were we?", "Your progress is saved. Jump back in and keep going."),
    ("A little every week", "Learning to code is a marathon. Today's lap: one lesson."),
    ("Weekend plan, sorted", "Learn something new in Dart before Monday. Start with one lesson."),
    ("Back to the editor", "Your code runner misses you. Write a few lines today."),
    ("Five minutes counts", "Not a full session? Answer a few quiz questions instead."),
    ("Don't break the chain", "You've already started. One more lesson keeps the momentum."),
    ("Your future self called", "They said thanks for practising Dart today."),
    ("Make Friday count", "Close out the week with a lesson you can finish in one sitting."),
    ("Ready when you are", "Dartic is open, your progress is saved, and the next lesson is short."),
    ("Unfinished business", "That lesson you started is still there. Let's finish it."),
    ("Coffee and code?", "Pair your next break with a quick Dartic lesson."),
    ("Quick check-in", "How's your Dart going? Open the app and see how far you've come."),
    ("Today's tiny goal", "Run one piece of code in Dartic. That's it. You've got this."),
    ("New week, same goal", "Become the developer you're aiming to be, one lesson at a time."),
    # ── The code runner ──
    ("Dart runs on your phone", "No laptop, no setup. Open the editor in Dartic and press Run."),
    ("Code anywhere", "On the bus, in a queue, on the couch. Dartic's runner works offline."),
    ("Try it, don't just read it", "Every lesson has a Practice button that opens it in the editor."),
    ("Break something today", "The best way to learn is to change the code and see what happens."),
    ("Write your first loop", "Or your hundredth. Open the Dartic editor and make it print something."),
    ("Pocket-sized IDE", "Highlighting, formatting and undo, all on your phone. Go write some Dart."),
    ("Run it and see", "Curious what a piece of Dart does? The editor will tell you in a second."),
    ("Offline? No problem", "Dartic runs your code right on the device. Practise anywhere."),
    ("Experiment time", "Take a lesson's example, tweak it, and press Run. That's real learning."),
    ("Print('hello, Friday')", "Open the Dartic editor and say hi to the weekend in code."),
    # ── Quizzes and lessons ──
    ("4,151 questions", "That's how many quiz questions Dartic has. How many can you get right?"),
    ("Quiz yourself", "Think you know null safety? A quick quiz will tell you for sure."),
    ("Test what you know", "Every lesson ends with a quiz. Prove to yourself it stuck."),
    ("73 lessons, one at a time", "You don't need to learn it all today. Just the next one."),
    ("Beat your last score", "Retake a quiz and see how much you've improved."),
    ("Learn it, then lock it in", "Reading a lesson is half the job. The quiz makes it stick."),
    ("Spot the bug", "Dartic's quizzes test whether you really understand the code. Try one."),
    ("Short lessons, real skills", "Each Dartic lesson fits in a coffee break. Start the next one."),
    ("Everyday analogies", "Tricky concept? Dartic explains every idea in plain language first."),
    ("From print() to isolates", "The Dart course covers it all. Where are you on the path?"),
    # ── Dart topics ──
    ("Null safety, mastered", "Never fear a null error again. Brush up in Dartic."),
    ("Async made simple", "Futures and async/await trip everyone up. Dartic makes them click."),
    ("Classes and objects", "The building blocks of every Dart app. Revisit them in a lesson today."),
    ("Collections unlocked", "Lists, sets and maps: master the tools you'll use every day."),
    ("Streams, explained", "Data that arrives over time. Learn how Dart handles it."),
    ("Mixins and generics", "Level up your Dart with the features pros use daily."),
    ("Records and patterns", "Modern Dart has some neat tricks. Learn them in Dartic."),
    ("Error handling", "Good code fails gracefully. Learn try, catch and finally in Dart."),
    ("Functions everywhere", "Closures, arrow functions, higher-order functions. Practise them today."),
    ("String it together", "Interpolation, formatting, parsing. Master Dart strings in one lesson."),
    # ── Flutter angle ──
    ("Want to build Flutter apps?", "Flutter is written in Dart. Strong Dart makes Flutter much easier."),
    ("Flutter starts here", "Every great Flutter dev knows their Dart. Keep building yours."),
    ("Async in Flutter", "API calls, loading states, streams. It's all Dart async. Learn it in Dartic."),
    ("Your app idea needs Dart", "Get the fundamentals solid and the app becomes the fun part."),
    ("Fewer Flutter bugs", "Most Flutter bugs are Dart bugs. A lesson a week goes a long way."),
    # ── Data structures course ──
    ("Big O, demystified", "Learn why some code is fast and some isn't. Start the data structures course."),
    ("Hash maps, explained", "The secret behind fast lookups. Learn how they work in Dart."),
    ("Climb the trees", "Binary trees, BSTs and traversals, built step by step in Dart."),
    ("Graphs aren't scary", "BFS, DFS and shortest paths, explained simply in Dartic."),
    ("Sorting, sorted", "Merge sort, quicksort and friends. See how they work, then code them."),
    ("Dynamic programming", "The topic everyone fears. Dartic breaks it into small steps."),
    ("38 lessons to interview-ready", "The data structures course takes you from Big O to DP. Keep going."),
    ("Stacks and queues", "Simple ideas that power real software. Learn them in one lesson."),
    ("Linked lists, linked up", "A classic interview topic, explained and built in Dart."),
    ("Think like an engineer", "Data structures change how you see problems. Continue the course today."),
    # ── Algorithm practice ──
    ("A problem for your Friday", "Pick one algorithm problem in Dartic and see if you can pass every test."),
    ("All tests passing?", "Real test cases check your solution. Can you get them all green?"),
    ("Easy, medium or hard?", "Choose your level and solve one problem today."),
    ("Interview prep, in your pocket", "Practise the problems companies ask, right on your phone."),
    ("Solve, run, pass", "Write your solution, run the tests and see exactly which cases pass."),
    ("Stuck on a problem?", "Take another look with fresh eyes. You might crack it today."),
    ("One problem a week", "That's 52 a year. Start this week's in Dartic."),
    ("Green ticks feel good", "Nothing beats seeing 3/3 passed. Go chase that feeling."),
    ("Warm up your brain", "A quick easy problem is the perfect Friday warm-up."),
    ("Ready for a challenge?", "Try a medium problem today. You're more ready than you think."),
    # ── Gems and solutions ──
    ("Really stuck?", "Use a gem to unlock a problem's solution and learn from it."),
    ("Learn from the solution", "Read the solution after you try. It's one of the fastest ways to improve."),
    ("Your gems are waiting", "Unlock a solution to a problem that beat you. Then try it again yourself."),
    ("Try first, then peek", "Give the problem your best shot. Gems are there if you need them."),
    # ── Encouragement ──
    ("Every expert was a beginner", "Keep showing up. One lesson at a time is how it's done."),
    ("Progress, not perfection", "You don't need to get it all right. You just need to keep going."),
    ("Confused? Good.", "Confusion means you're learning something new. Push through one more lesson."),
    ("You're further than you think", "Look back at what you've finished in Dartic. Then do the next one."),
    ("Bugs are teachers", "Every error message is a lesson in disguise. Open the editor and learn one."),
    ("Slow is still progress", "A lesson a week is 52 lessons a year. Keep stacking them."),
    ("Proud of you", "Learning to code takes guts. Keep going this weekend."),
    ("It clicks eventually", "That concept you're struggling with will make sense. Give it another go."),
    ("Show up for yourself", "Fifteen minutes of Dart today is an investment in you."),
    ("Doubt less, code more", "You can learn this. Open Dartic and prove it to yourself."),
    ("One more step", "You don't have to see the whole staircase. Just take the next lesson."),
    ("Builders keep building", "Every app you admire started with someone learning the basics."),
    ("Celebrate small wins", "Finished a lesson this week? That's a win. Go get another."),
    ("Keep your edge", "Skills fade without practice. A quick lesson keeps yours sharp."),
    ("Learning is a superpower", "And you're building yours, one Dart lesson at a time."),
    # ── Community ──
    ("Dartic is open source", "Spotted a typo or have a lesson idea? Contribute on GitHub."),
    ("Learn on any device", "Sign in and your progress follows you between phones."),
    ("Share the journey", "Know someone learning to code? Tell them about Dartic."),
    ("Help make Dartic better", "Found a bug or want a feature? Report it on GitHub."),
    ("Built for learners", "Free lessons, quizzes and a code runner. Make the most of it today."),
    ("Teach someone else", "Explaining a concept is the best test. Learn one in Dartic, then share it."),
]

assert len(MESSAGES) == 100, len(MESSAGES)


@dataclass
class Result:
    action: str  # "sent", "already_sent", "ended"
    index: int | None = None
    title: str | None = None
    message_id: str | None = None


def pick_index(recent: list[int], rng: random.Random) -> int:
    """A random message index not among `recent`."""
    blocked = set(recent[-RECENT_WINDOW:])
    choices = [i for i in range(len(MESSAGES)) if i not in blocked]
    return rng.choice(choices or range(len(MESSAGES)))


def send_weekly(
    db,
    send: Callable[[str, str], str],
    today: date,
    end_date: date = DEFAULT_END_DATE,
    rng: random.Random | None = None,
) -> Result:
    """Sends this week's notification. `send(title, body)` pushes to the
    topic and returns the message ID (injected so tests don't call FCM)."""
    if today > end_date:
        return Result("ended")

    ref = db.document(STATE_DOC)
    snap = ref.get()
    state = snap.to_dict() if snap.exists else {}
    if state.get("lastSent") == today.isoformat():
        return Result("already_sent")

    index = pick_index(list(state.get("recent") or []), rng or random.Random())
    title, body = MESSAGES[index]
    message_id = send(title, body)
    ref.set({
        "recent": (list(state.get("recent") or []) + [index])[-RECENT_WINDOW:],
        "lastSent": today.isoformat(),
    })
    return Result("sent", index, title, message_id)


def fcm_sender(title: str, body: str) -> str:
    """Pushes to TOPIC with firebase_admin (initialised by the caller)."""
    from firebase_admin import messaging

    return messaging.send(messaging.Message(
        topic=TOPIC,
        notification=messaging.Notification(title=title, body=body),
        data={"type": "weekly"},
        apns=messaging.APNSConfig(payload=messaging.APNSPayload(
            aps=messaging.Aps(sound="default"))),
    ))
