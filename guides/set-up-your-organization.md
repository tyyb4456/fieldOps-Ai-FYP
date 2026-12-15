# Set up your organization

This guide is for admins. It shows how to bring your skills, technicians, customers, and equipment into FieldOps AI, and how to let people sign in.

You can type everything in on the screens under **Setup**. For more than a handful of records, the import is faster: you fill in a spreadsheet, look at what it would change, and apply it.

## The order

Later files name records of earlier ones. For example, a technician has skills, so the skills must be there first.

| Step | What | Needs first | You can leave it out if … |
|---|---|---|---|
| 1 | Skills | | |
| 2 | Regions | | your technicians work everywhere |
| 3 | Equipment types | Skills | |
| 4 | Technicians | Skills, and regions if you use them | |
| 5 | Customers | | |
| 6 | Contact people | Customers | a customer does not sign in |
| 7 | Equipment | Equipment types and customers | |
| 8 | Invitations | Technicians and contact people | |

## How to import a file

1. Open **Setup**, then **Import**, and choose what you want to import.
2. Press **Download template** and open the file.
3. Delete the example row, and put in your own rows.
4. Save the file as CSV. In Excel, choose **CSV UTF-8 (Comma delimited)**. The plain "CSV" of Excel breaks letters like é or ü.
5. Choose the file and press **Upload and check**. Nothing is saved yet.
6. Look at the numbers: how many rows are new, how many change something, and how many have errors.
7. Press **Apply**. Rows with errors are left out, all others are saved.

**Rows with errors:** press **Download the rows with errors**. That file has only those rows, with the reason in the last two columns. Correct them and upload the file as it is. You do not need to delete the two columns.

You can cancel before you press Apply. Afterwards there is no "undo" for the whole file.

## Good to know

- **The same file again changes nothing.** Each record is found by its code or reference, so you can upload a longer version of the same file later.
- **An empty cell changes nothing.** To delete a value, use the screens.
- **A list in a cell replaces the whole list.** If a technician has `HVAC` and you import `ELEC`, they have only `ELEC` afterwards.
- **Codes and references never change.** With another code, it is a new record.
- **If somebody changes a record after your check,** that row is left out, and nothing is overwritten. Upload the file again.
- You have 7 days to apply a checked file. Files and rows are deleted 30 days after the end, the numbers stay.
- One file can have 5,000 rows and 5 MB. You can upload 20 files in one hour.

## The columns

The columns in bold must be in the file, and a new record needs a value in each of them. You can leave out the other columns.

| File | Columns |
|---|---|
| Skills | **`code`**, **`name`**, `description`, `active` |
| Regions | **`code`**, **`name`**, `active` |
| Equipment types | **`code`**, **`name`**, `required_skills`, `preferred_skills`, `active` |
| Technicians | **`employee_ref`**, **`name`**, **`email`**, `phone`, `time_zone`, `max_active_jobs`, `regions`, `skills`, `work_days`, `work_start`, `work_end`, `status` |
| Customers | **`account_ref`**, **`name`**, `email`, `phone`, `address`, `status` |
| Contact people | **`account_ref`**, **`name`**, **`email`**, `phone` |
| Equipment | **`asset_ref`**, **`account_ref`**, **`asset_type`**, `manufacturer`, `model`, `serial_number`, `region`, `site_address`, `install_date`, `status` |

How to write the values:

| Column | Example |
|---|---|
| `active` | `yes` or `no` |
| `required_skills`, `preferred_skills`, `regions` | `HVAC;ELEC` |
| `skills` of a technician | `HVAC:expert;ELEC:qualified:2027-06-30`. The date is the last day, for example of a certificate. |
| `work_days` | `MON;TUE;WED;THU;FRI` |
| `work_start`, `work_end` | `08:00` and `17:00`, the same on each of the days |
| `time_zone` | `Asia/Karachi` |
| `status` of a technician or customer | `active` or `inactive` |
| `status` of equipment | `active` or `retired` |
| `install_date` | `2024-05-31` |

**Excel changes some values when it opens a CSV file.** A date can turn into `31/05/2024`, and a number can lose its first zero. Format these columns as text before you type, and look at the check before you apply.

**Only on the screens:** breaks in a working day, night shifts, different hours on different days, time off, and deleting a value.

## Invite people

An import never sends an email. When your technicians and contact people are there, open **Setup**, then **Invitations**. Select the people and press **Invite selected**.

Check the email addresses first: the address of a person cannot be corrected later.

## Are you done?

**Setup** shows **Ready for assignments** as soon as one technician can really take a job. That person has signed in, has work hours, has the skills that an equipment type needs, and has a region if you use regions. Until then, the page lists what is missing, with a link to each place.

## Photos and files

Customers can add photos and PDF files to their complaints, and technicians to their jobs. You see all of them on the complaint and on the review, under **Photos and files**, with who sent them. Customers never see the files of the technician. Press **Save** to download one. Nothing needs to be set up for this.
