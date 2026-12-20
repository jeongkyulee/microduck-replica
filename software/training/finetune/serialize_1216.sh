#!/usr/bin/env bash
# Parallel was slower overall (GPU 99%, kick 1.1s -> 5.3s/iter). Pause, then run one at a time.
RIGHT=863268; LEFT=880872; WALK=883108
kill -STOP $LEFT $WALK
while kill -0 $RIGHT 2>/dev/null; do sleep 10; done
kill -CONT $LEFT
while kill -0 $LEFT 2>/dev/null; do sleep 10; done
kill -CONT $WALK
