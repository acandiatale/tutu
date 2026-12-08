package com.example.shop.batch;

/** Bean of the second root context (WEB-INF/context-batch.xml), filled from WEB-INF/config/batch.properties. */
public class BatchSettings {
    private String jobName;
    private int chunkSize;

    public String getJobName() { return jobName; }

    public void setJobName(String jobName) { this.jobName = jobName; }

    public int getChunkSize() { return chunkSize; }

    public void setChunkSize(int chunkSize) { this.chunkSize = chunkSize; }
}
