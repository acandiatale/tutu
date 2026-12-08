package com.example.desk.support;

/** Does not use the framework; refers to AuditBridge, which does. Bean auditReport: property bridge (ref auditBridge). */
public class AuditReport {
    private AuditBridge bridge;

    public void setBridge(AuditBridge bridge) {
        this.bridge = bridge;
    }

    public String summary(String line) {
        return String.valueOf(bridge.record(line));
    }
}
