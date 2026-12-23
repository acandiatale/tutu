package com.example.desk.imports;

import java.io.IOException;

import org.apache.commons.cli.ParseException;
import org.apache.commons.csv.CSVFormat;
import org.apache.commons.csv.CSVParser;
import org.apache.commons.csv.CSVRecord;

import com.example.stamp.Stamp;

/** Reads rows and stamps them. No pom declares commons-csv and example-stamp: both are files in WEB-INF/lib. */
public class ImportService {

    public String read(String options, String rows) throws IOException, ParseException {
        StringBuilder out = new StringBuilder(new ImportOptions(options).desk());
        try (CSVParser parser = CSVParser.parse(rows, CSVFormat.DEFAULT)) {
            for (CSVRecord row : parser) {
                out.append(' ').append(Stamp.seal(row.get(0)));
            }
        }
        return out.toString();
    }
}
