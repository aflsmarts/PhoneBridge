"""Simulated phones for end-to-end testing and demos, with fault injection.

Nothing here touches real devices. The simulated Android phone keeps its storage in a
folder on the PC and answers the same ADB commands PhoneBridge sends to a real phone; the
simulated iPhone produces a realistic backup (HEIC photos with EXIF dates, Live Photos,
edits, an address book).
"""
