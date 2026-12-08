package com.example.desk.support;

import com.example.fw.core.FwResult;

/**
 * Hands every audit line to the framework: the framework writes the returned envelope to its transaction log when
 * the service call ends. Bean auditBridge: property channel.
 */
public class AuditBridge {
    private String channel = "audit";

    public void setChannel(String channel) {
        this.channel = channel;
    }

    public FwResult<String> record(String line) {
        return FwResult.ok(channel + ":" + line);
    }
}
