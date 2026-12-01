package com.example.notes;

import javax.sql.DataSource;
import org.springframework.boot.jdbc.DataSourceBuilder;

/** The read-only report database (H2 file, Hikari pool), built on demand by the nightly export: no bean. */
public final class ReportDataSources {

    private ReportDataSources() {
    }

    public static DataSource reportDatabase(String file, String user, String password) {
        return DataSourceBuilder.create().url("jdbc:h2:file:" + file + ";ACCESS_MODE_DATA=r")
                .username(user).password(password).build();
    }
}
