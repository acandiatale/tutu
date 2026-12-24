package com.example.museum.exhibit;

import com.example.museum.support.LabelPrinter;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.stereotype.Service;

/** Found by the component scan; takes the repository by its alias and the printer the XML defines. */
@Service
public class ExhibitService {

    @Autowired
    @Qualifier("exhibits")
    private ExhibitRepository repository;

    @Autowired
    private LabelPrinter labelPrinter;

    public String label(int id) {
        return labelPrinter.print(repository.titleOf(id));
    }
}
